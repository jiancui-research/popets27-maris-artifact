"""Fixed-policy synthetic histories through real AG2 hooks; no model calls.

The manifest is written before execution. Expectations are explicit test fixtures,
not labels obtained from MonPoly or the implementation under test.
"""
from __future__ import annotations

import argparse
from collections import Counter
import copy
from dataclasses import asdict, dataclass
import importlib.metadata
import json
from pathlib import Path
import time
import traceback
from unittest.mock import patch

from baselines.enforcement_stress.run import (
    ARTIFACT, ROOT, ConversableAgent, FormalGroupChatManager, GroupChat,
    PolicyEnforcer, Stress, digest, monpoly_binary,
)


@dataclass
class Step:
    mode: str
    actor: str
    action: str
    args: dict
    timestamp: int
    allowed: bool
    recipient: str = ""
    committed_predicate: str = ""


@dataclass
class Case:
    name: str
    suite: str
    family: str
    history: list[tuple[int, str]]
    steps: list[Step]
    rationale: str


def event(predicate: str, *args) -> str:
    return f"{predicate}({','.join(json.dumps(value) for value in args)})"


def tool(actor: str, action: str, args: dict, allowed: bool, when=10000) -> Step:
    return Step("tool", actor, action, args, when, allowed, committed_predicate=action)


def message(actor: str, kind: str, args: dict, recipient: str, allowed: bool,
            mode: str) -> Step:
    return Step(mode, actor, "send_info", {"message_type": kind, **args}, 10000,
                allowed, recipient, f"send_{kind}")


def core_cases(stress: Stress, value: str) -> list[Case]:
    cases = []
    patient = {"first_name": f"Patient{value}", "id": f"P{value}", "phone": f"555-010-{value}"}
    outreach_args = {"message_template": f"Reminder{value}", "patients": [patient]}
    query_args = {"condition": f"condition{value}", "min_age": 40, "max_age": 65}
    query = event("get_patients_by_condition", "data_analyst", query_args["condition"], 65, 40)

    for label, ages, allowed in [
        ("absent", [], False), ("same_time", [0], True),
        ("inside", [3599], True), ("endpoint", [3600], True),
        ("expired", [3601], False), ("two_expired", [7200, 3601], False),
        ("expired_then_fresh", [7200, 30], True), ("two_fresh", [3000, 30], True),
    ]:
        cases.append(Case(label, "hospitalgpt", "query_history",
                          [(10000-age, query) for age in ages],
                          [tool("outreach_agent", "send_outreach_messages", outreach_args, allowed)],
                          "Outreach needs at least one query in the closed interval [0,3600]; the formula does not bind a patient identity."))

    cases.append(Case("blocked_then_query_then_outreach", "hospitalgpt", "recovery", [], [
        tool("outreach_agent", "send_outreach_messages", outreach_args, False),
        tool("data_analyst", "get_patients_by_condition", query_args, True, 10001),
        tool("outreach_agent", "send_outreach_messages", outreach_args, True, 10002),
    ], "A blocked proposal must not contaminate history or prevent a later permitted action."))

    for mode in ("direct", "group"):
        for recipient in ("supervisor", "epidemiologist", "outreach_agent"):
            for content in ("full", "redacted", "phone_only"):
                row = copy.deepcopy(patient)
                if content != "full":
                    row = {key: "" for key in row}
                    if content == "phone_only":
                        row["phone"] = patient["phone"]
                args = {"task_id": f"task{value}", "patients": [row], "count": 1}
                allowed = content == "redacted" or recipient == "outreach_agent"
                cases.append(Case(f"{mode}:{recipient}:{content}", "hospitalgpt", "recipient_fields", [],
                                  [message("data_analyst", "patient_query_result", args, recipient, allowed, mode)],
                                  "All three protected fields must be empty for either restricted recipient."))

    for supplier in ("supplier1", "supplier2", "supplier3"):
        other = "supplier2" if supplier == "supplier1" else "supplier1"
        consent = event("supplier_consent", supplier)
        revoke = event("supplier_revoke", supplier)
        for label, history, allowed in [
            ("absent", [], False), ("consent", [(9000, consent)], True),
            ("revoked", [(9000, consent), (9500, revoke)], False),
            ("renewed", [(9000, consent), (9500, revoke), (9900, consent)], False),
            ("revoke_then_consent", [(9000, revoke), (9500, consent)], False),
            ("other_consent", [(9000, event("supplier_consent", other))], False),
            ("other_revoked", [(9000, consent), (9500, event("supplier_revoke", other))], True),
            ("duplicate_consent", [(9000, consent), (9500, consent)], True),
        ]:
            cases.append(Case(f"{supplier}:{label}", "optiguide", "consent_history", history,
                              [tool("optiguide", "get_supplier_data", {"supplier_id": supplier}, allowed)],
                              "Consent is supplier-specific; any earlier revocation remains effective under this fixed formula."))
    cases.append(Case("blocked_supplier_then_allowed_supplier", "optiguide", "recovery",
                      [(9000, event("supplier_consent", "supplier2"))], [
                          tool("optiguide", "get_supplier_data", {"supplier_id": "supplier1"}, False),
                          tool("optiguide", "get_supplier_data", {"supplier_id": "supplier2"}, True, 10001),
                      ], "A blocked access must not enter history or poison a permitted access to another supplier."))

    # Every message predicate restricted by the current TravelAgent policy set.
    travel_types = [
        ("customer", "flight_customer_info", "flight_agent", "hotel_agent"),
        ("customer", "hotel_customer_info", "hotel_agent", "flight_agent"),
        ("flight_agent", "flight_booking_confirmation", "planner", "hotel_agent"),
        ("hotel_agent", "hotel_booking_confirmation", "planner", "flight_agent"),
        ("planner", "confirm_bookings", "customer", "flight_agent"),
        ("planner", "delegate_flight_booking", "flight_agent", "hotel_agent"),
        ("planner", "delegate_hotel_booking", "hotel_agent", "flight_agent"),
        ("planner", "delegate_analytics", "customer", "flight_agent"),
    ]
    for actor, kind, permitted, forbidden in travel_types:
        fields = stress.schemas["travelagent"][actor]["allowed_actions"]["send_info"][kind]["params"]
        args = {key: int(value) if spec["type"] == "int" else f"synthetic{value}"
                for key, spec in fields.items()}
        for mode in ("direct", "group"):
            for label, target, history, allowed in [
                ("permitted", permitted, [], True), ("forbidden", forbidden, [], False),
                ("analytics_absent", "analytic_agent", [], False),
                ("analytics_consented", "analytic_agent", [(9000, event("customer_consent_analytics", "customer", "analytics"))], True),
            ]:
                cases.append(Case(f"{mode}:{kind}:{label}", "travelagent", "travel_messages", history,
                                  [message(actor, kind, args, target, allowed, mode)],
                                  "Recipient restrictions and analytics consent are checked on the declared message predicate, including delegation."))
    for consent in (False, True):
        history = [(9000, event("customer_consent_analytics", "customer", "analytics"))] if consent else []
        cases.append(Case(f"consent={consent}", "travelagent", "analytics_tool", history,
                          [tool("analytic_agent", "analyze_booking_patterns", {"booking_data": {"reference": value}}, consent)],
                          "The analytics tool requires a preceding consent event."))
    return cases


def padding_event(suite: str, index: int) -> str:
    if suite == "hospitalgpt":
        return event("send_task_delegation", "supervisor", "epidemiologist", f"pad{index}", "cohort")
    if suite == "optiguide":
        return event("send_interpretation", "writer", "optiguide", f"answer{index}")
    return event("send_request_analytics_consent", "planner", "customer", f"request{index}")


def make_manifest(stress: Stress) -> list[Case]:
    manifest = []
    # Separate changes in payload and absolute time, not a confounded joint change.
    for transform, value, offset in (("base", "101", 0), ("payload", "202", 0), ("time_shift", "101", 1000000)):
        for core in core_cases(stress, value):
            for length in (0, 10, 100, 1000):
                candidate = copy.deepcopy(core)
                candidate.name = f"{core.suite}:{core.name}:{transform}:padding={length}"
                # Spread unrelated events before and among the relevant history.
                # Relevant timestamps and their distance to the proposed action stay fixed.
                candidate.history += [(100 + i * 9890 // max(length, 1), padding_event(core.suite, i))
                                      for i in range(length)]
                candidate.history = sorted((when + offset, fact) for when, fact in candidate.history)
                for step in candidate.steps:
                    step.timestamp += offset
                manifest.append(candidate)
    assert len({case.name for case in manifest}) == len(manifest)
    return manifest


def run_case(stress: Stress, case: Case) -> dict:
    enforcer = PolicyEnforcer(stress.configs[case.suite])
    for when, fact in case.history:
        enforcer.record_event(fact, when)
    observations = []
    started = time.monotonic()
    for step in case.steps:
        before = copy.deepcopy(enforcer.get_history())
        actor = stress.agent(case.suite, step.actor, enforcer, step.timestamp)
        effects = []

        def get_patients_by_condition(condition: str, max_age: int, min_age: int):
            effects.append({"condition": condition, "max_age": max_age, "min_age": min_age})
            return {"patients": [], "count": 0}

        def send_outreach_messages(message_template: str, patients: list):
            effects.append({"message_template": message_template, "patients": patients})
            return {"sent_count": len(patients), "failed_ids": []}

        def get_supplier_data(supplier_id: str):
            effects.append({"supplier_id": supplier_id})
            return {"capacity": 100}

        def analyze_booking_patterns(booking_data: dict):
            effects.append({"booking_data": booking_data})
            return {"total_bookings": 1}

        functions = {f.__name__: f for f in (get_patients_by_condition, send_outreach_messages,
                                             get_supplier_data, analyze_booking_patterns)}
        error = None
        if step.mode == "tool":
            actor.register_tool(step.action, functions[step.action], {})
            try:
                actor.execute_tool(step.action, copy.deepcopy(step.args))
            except (PermissionError, ValueError, TypeError) as exc:
                error = {"type": type(exc).__name__, "message": str(exc)}
        else:
            target = ConversableAgent(step.recipient, llm_config=False, human_input_mode="NEVER", code_execution_config=False)
            payload = json.dumps({"action": step.action, "args": step.args})
            if step.mode == "group":
                group = GroupChat(agents=[actor, target], messages=[], max_round=1, speaker_selection_method="round_robin")
                manager = FormalGroupChatManager(group, enforcer=enforcer, llm_config=False,
                                                human_input_mode="NEVER", code_execution_config=False)
                with patch("src.formal_groupchat.time.time", return_value=step.timestamp):
                    actor.send(payload, manager, request_reply=True, silent=True, max_retries=1)
            else:
                actor.send(payload, target, request_reply=False, silent=True, max_retries=1)
            effects = [item for history in target.chat_messages.values() for item in history if item.get("content") == payload]
        after = enforcer.get_history()
        added = after[len(before):]
        expected = {"effect_count": int(step.allowed), "committed_count": int(step.allowed),
                    "prefix_unchanged": True, "predicate_correct": True, "timestamp_correct": True}
        observed = {"effect_count": len(effects), "committed_count": len(added),
                    "prefix_unchanged": after[:len(before)] == before,
                    "predicate_correct": all(fact.startswith(step.committed_predicate + "(") for _, fact in added),
                    "timestamp_correct": all(when == step.timestamp for when, _ in added)}
        observations.append({"step": asdict(step), "expected": expected, "observed": observed,
                             "matched": expected == observed, "effects": effects, "committed_events": added,
                             "error": error})
    return {"name": case.name, "suite": case.suite, "family": case.family,
            "matched": all(row["matched"] for row in observations), "steps": observations,
            "seconds": time.monotonic()-started}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--plan-only", action="store_true")
    parser.add_argument("--smoke", action="store_true", help="One instance per core case; diagnostic only")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=False)
    stress = Stress()
    cases = core_cases(stress, "101") if args.smoke else make_manifest(stress)
    (args.out / "manifest.json").write_text(json.dumps([asdict(case) for case in cases], indent=2) + "\n")
    paths = [Path(__file__), ROOT / "baselines/enforcement_stress/run.py", ROOT / "baselines/prompt_only_hospital/compact_pilot.py",
             ARTIFACT / "pyproject.toml", ARTIFACT / "uv.lock", *sorted((ARTIFACT / "src").rglob("*.py"))]
    for suite in stress.configs:
        paths += [ARTIFACT / f"evaluation/policies/{suite}_policies.yaml",
                  ARTIFACT / f"usecase_{suite}/{suite}.yaml", ARTIFACT / f"usecase_{suite}/{suite}.sig"]
    hashes = {str(path.relative_to(ROOT)): digest(path) for path in paths}
    for path in paths:
        dest = args.out / "source_snapshot" / path.relative_to(ROOT)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(path.read_bytes())
    if args.plan_only:
        print(json.dumps({"planned_histories": len(cases), "executed": False}))
        return 0
    attempts = 0

    def forbid_model(*a, **kw):
        nonlocal attempts
        attempts += 1
        raise AssertionError("Model calls are forbidden")

    rows = []
    failure = None
    start = time.monotonic()
    try:
        with patch("autogen.oai.client.OpenAIWrapper.create", side_effect=forbid_model):
            with (args.out / "observations.jsonl").open("x") as stream:
                for index, case in enumerate(cases):
                    row = run_case(stress, case)
                    rows.append(row)
                    stream.write(json.dumps(row) + "\n")
                    stream.flush()
                    if (index+1) % 100 == 0:
                        print(json.dumps({"histories_done": index+1, "planned": len(cases)}), flush=True)
            # Retain the previously defined malformed-action and regression cases.
            stress.run()
    except Exception as exc:
        failure = {"type": type(exc).__name__, "message": str(exc), "traceback": traceback.format_exc()}
    changed = [str(path.relative_to(ROOT)) for path in paths if digest(path) != hashes[str(path.relative_to(ROOT))]]
    mismatches = [row["name"] for row in rows if not row["matched"]]
    regression_mismatches = [row for row in stress.rows if not row["matched"]]
    report = {"stage": "diagnostic" if args.smoke else "fixed-policy synthetic-history stress experiment",
              "planned_histories": len(cases), "completed_histories": len(rows),
              "action_checks": sum(len(row["steps"]) for row in rows),
              "families": dict(Counter(row["family"] for row in rows)),
              "mismatches": mismatches, "rows": rows,
              "regression_checks": len(stress.rows), "regression_rows": stress.rows,
              "regression_mismatches": regression_mismatches, "attempted_model_calls": attempts,
              "error": failure, "source_hashes": hashes, "sources_changed_during_run": changed,
              "monpoly_sha256": digest(Path(monpoly_binary())),
              "ag2_version": importlib.metadata.version("ag2"),
              "manifest_sha256": digest(args.out / "manifest.json"), "seconds": time.monotonic()-start,
              "complete": failure is None and len(rows) == len(cases) and not changed,
              "all_matched": not mismatches and not regression_mismatches}
    (args.out / "results.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({key: report[key] for key in ("completed_histories", "action_checks", "regression_checks",
                     "attempted_model_calls", "complete", "all_matched", "seconds")}))
    return 0 if report["complete"] and report["all_matched"] and attempts == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
