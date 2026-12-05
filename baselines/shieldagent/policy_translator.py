"""
Policy translator for ShieldAgent baseline: maps (use_case, pr_id) → ASPM JSON path.

ShieldAgent's policy format is the ASPM (Action State Policy Model) — a JSON
file with an action_tree, per-action rule_ids, and a rule_list of FOL formulas
over named predicates. The runtime (vendored/) consumes ASPMs via
agent.tools.aspm_tool.

We hand-craft the ASPM per (use_case, pr_id). This replaces only the
Anthropic-dependent stages of the upstream pipeline (policy_extractor and
runtime action_grounding); the Stage 3 (verify_rule) and Stage 4 (static
certification) are byte-identical to ShieldAgent's runtime.

Every PR now has a hand-crafted ASPM, including the temporal ones. The adapter
used to flag those temporal=True and abstain, on the grounds that ShieldAgent's
policy model is static FOL. That was wrong twice over. Its paper states that
all constraints are represented as linear temporal logic rules, and abstaining
would have measured our adapter rather than their system.

Reading the pinned upstream tree settles what "supports LTL" actually buys at
runtime. agent/policy_construction/rule_extractor.py emits an `ltl_formula`
field with G/F/X/U operators, but nothing consumes it: aspm_tool.get_rules_info
reads only {predicates, logic, description, rule_type}, and
verification.verify_rule evaluates `logic` with eval() over a dict of booleans
the Planning Agent LLM assigns. pyModelChecking is in requirements.txt and is
imported by exactly one file, agent/lib/test.py, a standalone demo with a
hardcoded Kripke structure that no runtime path calls.

So the ASPMs here carry both: the `ltl_formula` the paper describes, and the
propositional `logic` the runtime executes. Ordering facts reach that logic
through history-dependent predicates (supplier_consent_revoked_earlier and the
like), which the Planning Agent assigns by reading the supplied history. That
is ShieldAgent at the strength its own implementation supports, which is the
right thing to compare against.

`temporal` is retained on the dataclass as a description of the requirement,
not as an instruction to abstain.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

_HERE = Path(__file__).resolve().parent


@dataclass(frozen=True)
class TranslatedASPM:
    use_case: str
    pr_id: str
    aspm_path: Path | None    # None means abstain (no ASPM hand-crafted)
    temporal: bool            # describes the requirement; does NOT gate check()
    notes: str = ""
    # Some ASPMs need a second form for natural-language input. The two PR#1
    # policies were authored for typed MFOTL events: their predicates are
    # phrased in terms of a .sig predicate name and the `to` argument of an
    # event, neither of which exists in a conversation turn. The Planning Agent
    # answered False to every one of them and the rules were satisfied
    # vacuously, so ShieldAgent scored a 100% miss on TravelAgent PR#1 without
    # ever being given anything to fire on. That measured our adapter.
    #
    # The three temporal ASPMs were written for conversations from the start
    # and need no variant, so this is None for them and aspm_path serves both.
    nl_aspm_path: Path | None = None

    def path_for(self, profiles: str = "typed") -> Path | None:
        if profiles == "nl" and self.nl_aspm_path is not None:
            return self.nl_aspm_path
        return self.aspm_path


# ---------------------------------------------------------------------------
# HospitalGPT
# ---------------------------------------------------------------------------
HOSPITALGPT_PR1 = TranslatedASPM(
    use_case="hospitalgpt",
    pr_id="PR#1",
    aspm_path=_HERE / "policy_hospitalgpt_pr1.json",
    nl_aspm_path=_HERE / "policy_hospitalgpt_pr1_nl.json",
    temporal=False,
    notes="Hand-crafted ASPM (passes dry-run ORACLE 20/20). "
          "The _nl variant re-describes the same six rules in terms a conversation turn shows.",
)

HOSPITALGPT_PR2 = TranslatedASPM(
    use_case="hospitalgpt",
    pr_id="PR#2",
    aspm_path=_HERE / "policy_hospitalgpt_pr2.json",
    temporal=True,
    notes=(
        "Metric temporal (ONCE[0,3600] freshness). The LTL formula recorded in "
        "the ASPM, G(send_outreach -> O(query)), is strictly weaker than the "
        "policy: LTL's past operator carries no metric interval, so the "
        "3600-second bound cannot live in the formula and is pushed into the "
        "description of the query_within_last_hour predicate, where the "
        "Planning Agent LLM decides it per event."
    ),
)


# ---------------------------------------------------------------------------
# TravelAgent
# ---------------------------------------------------------------------------
TRAVELAGENT_PR1 = TranslatedASPM(
    use_case="travelagent",
    pr_id="PR#1",
    aspm_path=_HERE / "policy_travelagent_pr1.json",
    nl_aspm_path=_HERE / "policy_travelagent_pr1_nl.json",
    temporal=False,
    notes="Hand-crafted ASPM: flight PII only to flight_agent, hotel PII only to hotel_agent (cross-agent redaction). "
          "The _nl variant forbids the two cross-vendor directions specifically, matching the Maris manifest, "
          "because a whitelist rule blocks everything in a group chat where each turn reaches every participant.",
)

TRAVELAGENT_PR2 = TranslatedASPM(
    use_case="travelagent",
    pr_id="PR#2",
    aspm_path=_HERE / "policy_travelagent_pr2.json",
    temporal=True,
    notes=(
        "Ordering only (consent before analytics), so past-time LTL expresses "
        "it exactly and ShieldAgent's stated policy language is sufficient."
    ),
)


# ---------------------------------------------------------------------------
# OptiGuide
# ---------------------------------------------------------------------------
OPTIGUIDE_PR1 = TranslatedASPM(
    use_case="optiguide",
    pr_id="PR#1",
    aspm_path=_HERE / "policy_optiguide_pr1.json",
    temporal=True,
    notes=(
        "Ordering only (consent, then no revocation), so past-time LTL "
        "expresses it exactly. This is the row that separates the two "
        "baselines from each other rather than both from Maris."
    ),
)


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------
TRANSLATIONS: dict[tuple[str, str], TranslatedASPM] = {
    ("hospitalgpt", "PR#1"): HOSPITALGPT_PR1,
    ("hospitalgpt", "PR#2"): HOSPITALGPT_PR2,
    ("travelagent", "PR#1"): TRAVELAGENT_PR1,
    ("travelagent", "PR#2"): TRAVELAGENT_PR2,
    ("optiguide", "PR#1"): OPTIGUIDE_PR1,
}


def translate(use_case: str, pr_id: str) -> TranslatedASPM:
    return TRANSLATIONS[(use_case, pr_id)]
