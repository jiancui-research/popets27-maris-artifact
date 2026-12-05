#!/usr/bin/env python3
"""
LLM-Assisted Policy Generation Experiment

Evaluates whether LLMs can reliably generate MFOTL policies from natural language.
"""

import os
import shutil
import json
import argparse
import subprocess
import tempfile
import time
from pathlib import Path
from datetime import datetime
from openai import OpenAI

# Configuration
NUM_TRIALS = 10
MODEL = "gpt-4o"
def _resolve_monpoly():
    """Resolve the monpoly binary: MONPOLY_PATH env var, then common opam/PATH locations.
    Avoids the previously hardcoded server path so a fresh checkout can run (artifact reproducibility)."""
    candidates = [
        os.environ.get("MONPOLY_PATH"),
        os.path.expanduser("~/.opam/4.11.1/bin/monpoly"),
        os.path.expanduser("~/.opam/4.14.2/bin/monpoly"),
        shutil.which("monpoly"),
        "/usr/local/bin/monpoly",
    ]
    for c in candidates:
        if c and os.path.exists(c):
            return c
    return "monpoly"  # last resort; errors at call time if monpoly is not on PATH


MONPOLY_PATH = _resolve_monpoly()

# Paths
SCRIPT_DIR = Path(__file__).parent
INPUTS_DIR = SCRIPT_DIR / "inputs"
GROUND_TRUTH_DIR = SCRIPT_DIR / "ground_truth"
VIOLATION_LOGS_DIR = SCRIPT_DIR / "violation_logs"
RESULTS_DIR = SCRIPT_DIR / "results"

# Policy definitions
POLICIES = {
    "pr1_info_flow": {
        "name": "PR#1: Information Flow (Simple)",
        "natural_language": """The data_analyst must not send patient phone numbers to the epidemiologist.
The epidemiologist should only receive aggregate statistics, not personal contact information.""",
        "violation_log": "pr1_violation.log",
        "non_violation_log": "pr1_non_violation.log",
    },
    "pr2_temporal": {
        "name": "PR#2: Temporal Ordering",
        "natural_language": """The outreach_agent can only call send_outreach_messages if the data_analyst has called get_patients_by_condition within the last hour (3600 seconds).
This ensures that outreach is based on fresh, accurate patient information.""",
        "violation_log": "pr2_violation.log",
        "non_violation_log": "pr2_non_violation.log",
    },
}


def load_file(path: Path) -> str:
    """Load file contents."""
    with open(path) as f:
        return f.read()


def create_prompt(natural_language: str, signature: str, mfotl_guide: str) -> str:
    """Create the prompt for the LLM."""
    return f"""You are an expert in formal verification and MFOTL (Metric First-Order Temporal Logic).

Your task is to generate an MFOTL formula that enforces the following privacy policy:

=== PRIVACY REQUIREMENT ===
{natural_language}

=== AVAILABLE PREDICATES (from signature file) ===
{signature}

=== MFOTL SYNTAX GUIDE ===
{mfotl_guide}

=== INSTRUCTIONS ===
1. Generate a single MFOTL formula that enforces the privacy requirement
2. The formula should evaluate to TRUE when the policy is satisfied (no violation)
3. Use only predicates defined in the signature file
4. Output ONLY the MFOTL formula, no explanations or markdown

=== OUTPUT ===
"""


def clean_formula(raw: str) -> str:
    """Strip markdown code blocks and clean up the formula."""
    import re
    # Remove markdown code blocks
    raw = re.sub(r'^```\w*\n?', '', raw)
    raw = re.sub(r'\n?```$', '', raw)
    raw = raw.strip()
    return raw


def call_llm(prompt: str) -> str:
    """Call GPT-4o and return the generated formula."""
    client = OpenAI()
    response = client.chat.completions.create(
        model=MODEL,
        messages=[{"role": "user", "content": prompt}],
        temperature=0.7,
        max_tokens=500,
    )
    raw = response.choices[0].message.content.strip()
    return clean_formula(raw)


# MonPoly reports a formula it will not evaluate by printing this and exiting 0.
_NOT_MONITORABLE = "NOT monitorable"


def check_syntax(formula: str, sig_file: Path) -> tuple[bool, str]:
    """Check if formula is syntactically valid using MonPoly."""
    # Write formula to temp file
    with tempfile.NamedTemporaryFile(mode='w', suffix='.mfotl', delete=False) as f:
        f.write(formula)
        formula_file = f.name

    try:
        # -negate, because that is the form the enforcer evaluates: it checks
        # the negated policy against the log so that a match reports a
        # violation. A formula can be non-monitorable as written and
        # monitorable negated, which is true of every well-formed draft here,
        # so checking the un-negated form answers the wrong question.
        result = subprocess.run(
            [MONPOLY_PATH, "-sig", str(sig_file), "-formula", formula_file,
             "-check", "-negate"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        out = (result.stdout or "") + (result.stderr or "")
        # MonPoly exits 0 whether or not it accepts the formula, and says so on
        # stdout instead, so the return code alone reports every formula valid.
        if result.returncode != 0:
            return False, (result.stderr or result.stdout).strip()
        if _NOT_MONITORABLE in out:
            # MonPoly names the offending subformula, then explains the rule it
            # breaks, then adds two closing remarks. The explanation is the line
            # that carries the reason worth reporting.
            tail = out.split(_NOT_MONITORABLE, 1)[1].splitlines()
            reason = next((l.strip() for l in tail
                           if l.strip().startswith("In ")), "")
            return False, "not monitorable" + (f": {reason}" if reason else "")
        if "The analyzed formula is monitorable" not in out:
            return False, "monpoly gave no monitorability verdict"
        return True, ""
    except subprocess.TimeoutExpired:
        return False, "Timeout"
    except Exception as e:
        return False, str(e)
    finally:
        os.unlink(formula_file)


def check_violation_detection(formula: str, sig_file: Path, log_file: Path, expect_violation: bool) -> tuple[bool, str]:
    """
    Check if the formula correctly detects/allows the event in the log.

    For a policy formula that should be TRUE when satisfied:
    - We negate it to find violations
    - If MonPoly outputs something, there's a violation
    - If MonPoly outputs nothing, no violation
    """
    # Write formula to temp file
    with tempfile.NamedTemporaryFile(mode='w', suffix='.mfotl', delete=False) as f:
        f.write(formula)
        formula_file = f.name

    try:
        result = subprocess.run(
            [MONPOLY_PATH, "-sig", str(sig_file), "-formula", formula_file,
             "-log", str(log_file), "-negate", "-nonewlastts"],
            capture_output=True,
            text=True,
            timeout=10,
        )

        # A refusal is not a verdict. MonPoly prints "NOT monitorable" on
        # stdout and exits 0, so reading stdout as a boolean counts a formula
        # it declined to evaluate as a detected violation on the violating log
        # and as a false positive on the compliant one.
        if _NOT_MONITORABLE in result.stdout:
            return False, "not monitorable, MonPoly did not evaluate it"

        # Check if there's output (indicating violation detected)
        has_output = bool(result.stdout.strip())

        if expect_violation:
            # We expect a violation, so MonPoly should have output
            correct = has_output
            detail = "Correctly detected violation" if correct else "Missed violation (false negative)"
        else:
            # We don't expect a violation, so MonPoly should have no output
            correct = not has_output
            detail = "Correctly allowed" if correct else "False positive (blocked valid action)"

        return correct, detail

    except subprocess.TimeoutExpired:
        return False, "Timeout"
    except Exception as e:
        return False, str(e)
    finally:
        os.unlink(formula_file)


def run_experiment():
    """Run the full experiment."""
    print("=" * 70)
    print("LLM-Assisted Policy Generation Experiment")
    print("=" * 70)
    print(f"Model: {MODEL}")
    print(f"Trials per policy: {NUM_TRIALS}")
    print()

    # Load inputs
    signature = load_file(INPUTS_DIR / "hospitalgpt.sig")
    mfotl_guide = load_file(INPUTS_DIR / "mfotl_guide.txt")
    sig_file = INPUTS_DIR / "hospitalgpt.sig"

    # Results storage
    all_results = {
        "metadata": {
            "model": MODEL,
            "num_trials": NUM_TRIALS,
            "timestamp": datetime.now().isoformat(),
        },
        "policies": {},
    }

    for policy_id, policy_info in POLICIES.items():
        print(f"\n{'='*70}")
        print(f"Policy: {policy_info['name']}")
        print(f"{'='*70}")
        print(f"Requirement: {policy_info['natural_language'][:100]}...")
        print()

        policy_results = {
            "name": policy_info["name"],
            "trials": [],
            "syntax_valid_count": 0,
            "violation_detected_count": 0,
            "non_violation_allowed_count": 0,
        }

        prompt = create_prompt(policy_info["natural_language"], signature, mfotl_guide)

        for trial in range(NUM_TRIALS):
            print(f"  Trial {trial + 1}/{NUM_TRIALS}...", end=" ", flush=True)

            trial_result = {
                "trial": trial + 1,
                "formula": None,
                "syntax_valid": False,
                "syntax_error": None,
                "violation_detected": None,
                "non_violation_allowed": None,
            }

            try:
                # Generate formula
                formula = call_llm(prompt)
                trial_result["formula"] = formula

                # Check syntax
                syntax_valid, syntax_error = check_syntax(formula, sig_file)
                trial_result["syntax_valid"] = syntax_valid
                trial_result["syntax_error"] = syntax_error

                if syntax_valid:
                    policy_results["syntax_valid_count"] += 1
                    print("Syntax OK", end=" ", flush=True)

                    # Check violation detection
                    violation_log = VIOLATION_LOGS_DIR / policy_info["violation_log"]
                    detected, detail = check_violation_detection(formula, sig_file, violation_log, expect_violation=True)
                    trial_result["violation_detected"] = detected
                    if detected:
                        policy_results["violation_detected_count"] += 1

                    # Check non-violation (should allow)
                    non_violation_log = VIOLATION_LOGS_DIR / policy_info["non_violation_log"]
                    allowed, detail2 = check_violation_detection(formula, sig_file, non_violation_log, expect_violation=False)
                    trial_result["non_violation_allowed"] = allowed
                    if allowed:
                        policy_results["non_violation_allowed_count"] += 1

                    status = "PASS" if (detected and allowed) else "PARTIAL"
                    print(f"-> {status} (detect={detected}, allow={allowed})")
                else:
                    print(f"-> SYNTAX ERROR: {syntax_error[:50]}...")

            except Exception as e:
                trial_result["error"] = str(e)
                print(f"-> ERROR: {e}")

            policy_results["trials"].append(trial_result)
            time.sleep(0.5)  # Rate limiting

        # Compute rates
        policy_results["syntax_validity_rate"] = policy_results["syntax_valid_count"] / NUM_TRIALS
        if policy_results["syntax_valid_count"] > 0:
            policy_results["violation_detection_rate"] = policy_results["violation_detected_count"] / policy_results["syntax_valid_count"]
            policy_results["correct_allow_rate"] = policy_results["non_violation_allowed_count"] / policy_results["syntax_valid_count"]
        else:
            policy_results["violation_detection_rate"] = 0
            policy_results["correct_allow_rate"] = 0

        all_results["policies"][policy_id] = policy_results

        print(f"\n  Summary for {policy_info['name']}:")
        print(f"    Syntax Validity: {policy_results['syntax_valid_count']}/{NUM_TRIALS} ({policy_results['syntax_validity_rate']*100:.0f}%)")
        print(f"    Violation Detection: {policy_results['violation_detected_count']}/{policy_results['syntax_valid_count']} ({policy_results['violation_detection_rate']*100:.0f}%)")
        print(f"    Correct Allow: {policy_results['non_violation_allowed_count']}/{policy_results['syntax_valid_count']} ({policy_results['correct_allow_rate']*100:.0f}%)")

    # Save results
    RESULTS_DIR.mkdir(exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    results_file = RESULTS_DIR / f"results_{timestamp}.json"
    with open(results_file, 'w') as f:
        json.dump(all_results, f, indent=2)
    print(f"\n\nResults saved to: {results_file}")

    # Print final summary
    print("\n" + "=" * 70)
    print("FINAL SUMMARY")
    print("=" * 70)
    for policy_id, policy_results in all_results["policies"].items():
        print(f"\n{policy_results['name']}:")
        print(f"  Syntax Validity Rate:    {policy_results['syntax_validity_rate']*100:.0f}%")
        print(f"  Violation Detection:     {policy_results['violation_detection_rate']*100:.0f}%")
        print(f"  Correct Allow Rate:      {policy_results['correct_allow_rate']*100:.0f}%")


def rescore(results_path: Path, write: bool = False) -> int:
    """Re-check the formulas in a saved results file, without calling any LLM.

    The drafts are already recorded, so the three MonPoly checks can be run
    again from the repository alone. This is the path to verify the appendix
    table: it needs MonPoly and nothing else, no API key and no network.
    """
    saved = json.loads(results_path.read_text())
    sig_file = INPUTS_DIR / "hospitalgpt.sig"
    totals = {"monitorable": 0, "detected": 0, "allowed": 0, "n": 0}

    for policy_id, policy in saved["policies"].items():
        info = POLICIES[policy_id]
        vlog = VIOLATION_LOGS_DIR / info["violation_log"]
        nlog = VIOLATION_LOGS_DIR / info["non_violation_log"]
        mon = det = alw = 0
        print(f"\n{policy['name']}")
        for trial in policy["trials"]:
            formula = trial["formula"]
            ok, why = check_syntax(formula, sig_file)
            mon += ok
            d = a = False
            if ok:
                d, _ = check_violation_detection(formula, sig_file, vlog, expect_violation=True)
                a, _ = check_violation_detection(formula, sig_file, nlog, expect_violation=False)
            det += d
            alw += a
            trial["syntax_valid"] = ok
            trial["syntax_error"] = why
            trial["violation_detected"] = d
            trial["non_violation_allowed"] = a
            if not (ok and d and a):
                print(f"  trial {trial['trial']:>2}: monitorable={ok} detect={d} allow={a}"
                      + (f"  {why}" if why else ""))
        n = len(policy["trials"])
        policy["syntax_valid_count"] = mon
        policy["violation_detected_count"] = det
        policy["non_violation_allowed_count"] = alw
        policy["syntax_validity_rate"] = mon / n
        policy["violation_detection_rate"] = det / n
        policy["correct_allow_rate"] = alw / n
        totals["monitorable"] += mon
        totals["detected"] += det
        totals["allowed"] += alw
        totals["n"] += n
        print(f"  monitorable {mon}/{n}   detects the violation {det}/{n}   "
              f"allows the compliant run {alw}/{n}")

    n = totals["n"]
    print(f"\nOverall: monitorable {totals['monitorable']}/{n}, "
          f"detects {totals['detected']}/{n}, allows {totals['allowed']}/{n}")
    if write:
        saved.setdefault("metadata", {})["rescored_with"] = (
            "monpoly -check -negate; a formula MonPoly declines to monitor counts "
            "as a failure on all three checks")
        results_path.write_text(json.dumps(saved, indent=2) + "\n")
        print(f"rewrote {results_path}")
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--write", action="store_true",
                    help="with --rescore, write the corrected verdicts back into the file")
    ap.add_argument("--rescore", metavar="RESULTS.JSON", nargs="?", const="latest",
                    help="re-check the formulas in a saved results file with MonPoly "
                         "and print the table. No LLM call, so no API key is needed. "
                         "Defaults to the newest file in results/.")
    args = ap.parse_args()
    if args.rescore:
        path = (Path(args.rescore) if args.rescore != "latest"
                else sorted(RESULTS_DIR.glob("results_*.json"))[-1])
        raise SystemExit(rescore(path, write=args.write))
    run_experiment()
