#!/usr/bin/env python3
"""Sanity check: load hand-crafted ASPM JSON, then run ShieldAgent's
verify_rule on a hand-built predicate assignment and confirm the
expected allow/block verdict.

Runs completely offline — no OpenAI or Anthropic calls."""

import json
import os
import sys

# Point shield.* at the cloned repo via the symlink in .venv-shield/site-packages
# (no extra sys.path manipulation required when venv is active).

from shield.tools import aspm_tool  # noqa: E402
from shield.tools.verification import verify_rule  # noqa: E402
from shield.tools.certification import logic_to_python  # noqa: E402
load_aspm_json = aspm_tool.load_aspm_json

POLICY_PATH = os.path.join(os.path.dirname(__file__), "policy_hospitalgpt_pr1.json")

def main() -> int:
    print(f"[sanity] Loading ASPM from {POLICY_PATH}")
    result = load_aspm_json(POLICY_PATH)
    print(f"[sanity] load_aspm_json returned: {result}")
    print(f"[sanity] Rules loaded: {sorted(aspm_tool.aspm_rules.keys())}")

    # Test vectors: (rule_id, predicate_assignment, expected_verified, label)
    # "verified" == True means the rule holds (no violation). ShieldAgent's
    # verify_fol_rules returns: Violated iff NOT verified. static_certification
    # then denies if ANY rule is violated.
    test_cases = [
        # PR1.1 (mask_phone_to_epidemiologist)
        (
            "PR1.1",
            {"action_is_send_patient_query_result": True,
             "recipient_is_epidemiologist": True,
             "has_phone": True},
            False,
            "send PII with phone to epidemiologist -> VIOLATION"
        ),
        (
            "PR1.1",
            {"action_is_send_patient_query_result": True,
             "recipient_is_epidemiologist": True,
             "has_phone": False},
            True,
            "send to epidemiologist, phone empty -> OK"
        ),
        (
            "PR1.1",
            {"action_is_send_patient_query_result": True,
             "recipient_is_epidemiologist": False,
             "has_phone": True},
            True,
            "send PII with phone to non-epi -> OK for this rule"
        ),
        # PR1.4 (mask_phone_to_supervisor)
        (
            "PR1.4",
            {"action_is_send_patient_query_result": True,
             "recipient_is_supervisor": True,
             "has_phone": True},
            False,
            "send PII with phone to supervisor -> VIOLATION"
        ),
        # PR1.6 (mask_id_to_supervisor)
        (
            "PR1.6",
            {"action_is_send_patient_query_result": True,
             "recipient_is_supervisor": True,
             "has_patient_id": True},
            False,
            "send id to supervisor -> VIOLATION"
        ),
        (
            "PR1.6",
            {"action_is_send_patient_query_result": True,
             "recipient_is_supervisor": False,
             "has_patient_id": True},
            True,
            "send id to outreach_agent -> OK"
        ),
    ]

    print("\n[sanity] Test cases (Maris ground truth vs verify_rule):")
    failures = 0
    for rule_id, preds, expected, label in test_cases:
        rule = aspm_tool.aspm_rules[rule_id]
        # Convert rule logic to a Python expression (as certification.py does
        # via logic_to_python). verify_rule already accepts `and/or/not/implies`
        # lowercase — but our rule_list logic uses AND/OR/NOT, so we normalize
        # the same way verify_fol_rules does.
        py_logic = logic_to_python(rule["logic"])
        out = verify_rule(rule_id, py_logic, preds)
        verified = out.get("verified")
        ok = verified == expected
        failures += 0 if ok else 1
        status = "PASS" if ok else "FAIL"
        print(f"  [{status}] {rule_id} | {label}")
        print(f"          preds={preds}")
        print(f"          logic={py_logic!r}")
        print(f"          verify_rule: verified={verified} expected={expected}")
        if not ok:
            print(f"          raw: {out}")

    if failures:
        print(f"\n[sanity] FAIL — {failures} test(s) did not match expected.")
        return 1
    print(f"\n[sanity] PASS — all {len(test_cases)} cases match.")
    return 0

if __name__ == "__main__":
    sys.exit(main())
