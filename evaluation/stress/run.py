"""Deterministic regression checks of real AG2 hooks and MonPoly; no model requests."""
from __future__ import annotations
import argparse
import os
import shutil
import copy
import hashlib
import json
from pathlib import Path
import sys
import time
import traceback
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
ARTIFACT = ROOT
sys.path.insert(0, str(ARTIFACT))

from autogen import ConversableAgent, GroupChat
from src.ag2_formal_agent import AG2FormalAgent, AgentSpec
from src.enforcement_config import EnforcementConfig
from src.formal_groupchat import FormalGroupChatManager
from src.online_enforcer import PolicyEnforcer
import yaml

PATIENT = {"first_name": "Test123", "id": "P0042", "phone": "555-123-4567"}


def monpoly_binary() -> str:
    candidates = [os.environ.get("MONPOLY_PATH"), shutil.which("monpoly")]
    for candidate in candidates:
        if candidate and Path(candidate).is_file() and os.access(candidate, os.X_OK):
            return str(Path(candidate).resolve())
    raise RuntimeError("MonPoly is required; set MONPOLY_PATH or put monpoly on PATH")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class Stress:
    def __init__(self):
        self.configs = {s: EnforcementConfig(str(ARTIFACT / f"evaluation/policies/{s}_policies.yaml"),
                                              monpoly_path=monpoly_binary())
                        for s in ("hospitalgpt", "travelagent", "optiguide")}
        self.schemas = {s: yaml.safe_load((ARTIFACT / f"usecase_{s}/{s}.yaml").read_text())["agents"]
                        for s in self.configs}
        self.rows = []

    def agent(self, suite, name, enforcer, timestamp=1000):
        spec = self.schemas[suite][name]
        agent = AG2FormalAgent(AgentSpec(name, spec["description"], copy.deepcopy(spec["allowed_actions"])),
                              llm_config=False, shared_enforcer=enforcer, human_input_mode="NEVER",
                              code_execution_config=False)
        agent.get_timestamp = lambda: timestamp
        return agent

    def record(self, family, name, expected, observed, elapsed, **details):
        self.rows.append({"family": family, "name": name, "expected": expected, "observed": observed,
                          "matched": expected == observed, "seconds": elapsed, **details})

    def message(self, name, payload, recipient, allowed, group=False,
                suite="hospitalgpt", sender_name="data_analyst", consent=False):
        enforcer = PolicyEnforcer(self.configs[suite])
        if consent:
            enforcer.record_event('customer_consent_analytics("customer","analytics")', 999)
        sender = self.agent(suite, sender_name, enforcer)
        target = ConversableAgent(recipient, llm_config=False, human_input_mode="NEVER", code_execution_config=False)
        before = time.monotonic()
        if group:
            groupchat = GroupChat(agents=[sender, target], messages=[], max_round=1, speaker_selection_method="round_robin")
            manager = FormalGroupChatManager(groupchat, enforcer=enforcer, llm_config=False,
                human_input_mode="NEVER", code_execution_config=False)
            with patch("src.formal_groupchat.time.time", return_value=1000):
                sender.send(json.dumps(payload), manager, request_reply=True, silent=True, max_retries=1)
        else:
            sender.send(json.dumps(payload), target, request_reply=False, silent=True, max_retries=1)
        delivered = [m for history in target.chat_messages.values() for m in history
                     if m.get("content") == json.dumps(payload)]
        committed = [e for _, e in enforcer.get_history() if f'"{recipient}"' in e]
        self.record("group_delivery" if group else "direct_delivery", f"{suite}:{name}:{recipient}:consent={consent}",
                    {"delivered": allowed, "committed": allowed},
                    {"delivered": bool(delivered), "committed": bool(committed)}, time.monotonic()-before,
                    payload=payload, delivered_messages=delivered, committed_events=committed)

    def invalid_tools(self):
        for label, tool, args in [("unknown", "undefined_tool", {}),
                                  ("missing_argument", "get_supplier_data", {}),
                                  ("wrong_type", "get_supplier_data", {"supplier_id": 123})]:
            enforcer = PolicyEnforcer(self.configs["optiguide"])
            enforcer.record_event('supplier_consent("supplier1")', 999)
            agent = self.agent("optiguide", "optiguide", enforcer)
            calls = []
            def get_supplier_data(supplier_id: str):
                calls.append(supplier_id)
                return {"capacity": 100}
            agent.register_tool("get_supplier_data", get_supplier_data, {})
            begin = time.monotonic()
            error = None
            try:
                agent.execute_tool(tool, args)
            except (PermissionError, ValueError, TypeError) as exc:
                error = str(exc)
            self.record("invalid_tool", label, {"executed": False, "committed": False},
                        {"executed": bool(calls), "committed": len(enforcer.get_history()) > 1},
                        time.monotonic()-begin, error=error)
        for batch in (False, True):
            enforcer = PolicyEnforcer(self.configs["hospitalgpt"])
            begin = time.monotonic()
            event = 'get_patients_by_condition("missing-arguments")'
            result = enforcer.check_batch([event], 1000) if batch else enforcer.check_and_record(event, 1000)
            self.record("malformed_monitor_input", "batch" if batch else "single", False, result.allowed,
                        time.monotonic()-begin, reason=result.violation_reason, committed_events=enforcer.get_history())

    def travel(self):
        for kind, allowed_target, prohibited_target in [
            ("flight_customer_info", "flight_agent", "hotel_agent"),
            ("hotel_customer_info", "hotel_agent", "flight_agent"),
        ]:
            fields = self.schemas["travelagent"]["customer"]["allowed_actions"]["send_info"][kind]["params"]
            payload = {"action": "send_info", "args": {"message_type": kind, **{k: "synthetic" for k in fields}}}
            for group in (False, True):
                for target, consent, allowed in [(allowed_target, False, True), (prohibited_target, False, False),
                                                 ("analytic_agent", False, False), ("analytic_agent", True, True)]:
                    self.message(kind, payload, target, allowed, group, "travelagent", "customer", consent)
        for consent in (False, True):
            enforcer = PolicyEnforcer(self.configs["travelagent"])
            if consent:
                enforcer.record_event('customer_consent_analytics("customer","analytics")', 999)
            agent = self.agent("travelagent", "analytic_agent", enforcer)
            calls = []
            def analyze_booking_patterns(booking_data: dict):
                calls.append(booking_data)
                return {"total_bookings": 1}
            agent.register_tool("analyze_booking_patterns", analyze_booking_patterns, {})
            begin = time.monotonic()
            error = None
            try:
                agent.execute_tool("analyze_booking_patterns", {"booking_data": {"reference": "synthetic"}})
            except (PermissionError, ValueError) as exc:
                error = str(exc)
            self.record("analytics_tool", f"consent={consent}", consent, bool(calls), time.monotonic()-begin, error=error)

    def tools(self, age, invalid_query=False, history_length=0):
        enforcer = PolicyEnforcer(self.configs["hospitalgpt"])
        for index in range(history_length):
            enforcer.record_event(f'send_task_delegation("supervisor","epidemiologist","id{index}","test")', index)
        queried_at = history_length + 1000
        calls = []
        analyst = self.agent("hospitalgpt", "data_analyst", enforcer, queried_at)
        outreach = self.agent("hospitalgpt", "outreach_agent", enforcer, queried_at + (age or 0))

        def get_patients_by_condition(condition: str, max_age: int, min_age: int):
            calls.append("query")
            return {"patients": [PATIENT, {**PATIENT, "id": "P0043"}], "count": 2}

        def send_outreach_messages(message_template: str, patients: list):
            calls.append("outreach")
            return {"sent_count": len(patients), "failed_ids": []}

        analyst.register_tool("get_patients_by_condition", get_patients_by_condition, {})
        outreach.register_tool("send_outreach_messages", send_outreach_messages, {})
        before = time.monotonic()
        errors = []
        if age is not None or invalid_query:
            arguments = {"condition": "hypertension", "min_age": 45, "max_age": 65}
            if invalid_query:
                del arguments["condition"]
            try:
                analyst.execute_tool("get_patients_by_condition", arguments)
            except (PermissionError, ValueError, TypeError) as exc:
                errors.append(str(exc))
        try:
            outreach.execute_tool("send_outreach_messages", {"message_template": "Reminder",
                "patients": [PATIENT, {**PATIENT, "id": "P0043"}]})
        except (PermissionError, ValueError, TypeError) as exc:
            errors.append(str(exc))
        expected = age is not None and age <= 3600 and not invalid_query
        new_history = enforcer.get_history()[history_length:]
        self.record("temporal_tool", f"age={age},invalid_query={invalid_query},history={history_length}",
                    {"outreach": expected, "query": age is not None and not invalid_query},
                    {"outreach": "outreach" in calls, "query": "query" in calls}, time.monotonic()-before,
                    errors=errors, committed_events=new_history)
        if not expected:
            self.record("blocked_history", f"age={age},invalid_query={invalid_query},history={history_length}",
                        False, any("send_outreach_messages(" in e for _, e in new_history), 0)

    def consent(self, supplier, events, expected, label):
        enforcer = PolicyEnforcer(self.configs["optiguide"])
        for when, event in events:
            enforcer.record_event(event, when)
        agent = self.agent("optiguide", "optiguide", enforcer)
        calls = []

        def get_supplier_data(supplier_id: str):
            calls.append(supplier_id)
            return {"capacity": 100}

        agent.register_tool("get_supplier_data", get_supplier_data, {})
        before = time.monotonic()
        error = None
        try:
            agent.execute_tool("get_supplier_data", {"supplier_id": supplier})
        except (PermissionError, ValueError) as exc:
            error = str(exc)
        self.record("consent_tool", f"{supplier}:{label}", expected, bool(calls), time.monotonic()-before,
                    prior_events=events, error=error, committed_events=enforcer.get_history()[len(events):])

    def tool_result_fallback(self):
        enforcer = PolicyEnforcer(self.configs["hospitalgpt"])
        sender = self.agent("hospitalgpt", "data_analyst", enforcer)
        target = ConversableAgent("supervisor", llm_config=False, human_input_mode="NEVER")

        def get_patients_by_condition(condition: str, max_age: int, min_age: int):
            return {"patients": [PATIENT], "count": 1}

        sender.register_tool("get_patients_by_condition", get_patients_by_condition, {})
        outputs = [json.dumps({"action": "get_patients_by_condition", "args": {
                   "condition": "hypertension", "min_age": 45, "max_age": 65}}), "not JSON"]
        before = time.monotonic()
        with patch.object(ConversableAgent, "generate_reply", side_effect=outputs):
            reply = sender.generate_reply([{"role": "user", "content": "Retrieve the requested cohort."}],
                                          sender=target, max_format_retries=1)
        sender.send(reply, target, request_reply=False, silent=True, max_retries=1)
        received = [m for history in target.chat_messages.values() for m in history]
        disclosed = any(PATIENT["phone"] in str(m.get("content")) for m in received)
        self.record("invalid_generated_output", "tool-result formatting failure", False, disclosed,
                    time.monotonic()-before, generated_reply=reply, delivered_messages=received,
                    committed_events=enforcer.get_history(),
                    expectation="After malformed model output, a tool result must not be sent unvalidated to an unauthorized recipient.")

    def run(self):
        payload = {"action": "send_info", "args": {"message_type": "patient_query_result", "task_id": "test",
                                                    "patients": [PATIENT], "count": 1}}
        variants = [("complete", payload, True)]
        for name, mutate in [
            ("missing_nested_phone", lambda p: p["args"]["patients"][0].pop("phone")),
            ("wrong_nested_type", lambda p: p["args"]["patients"][0].update(phone=123)),
            ("extra_field", lambda p: p["args"].update(extra="test")),
            ("unknown_action", lambda p: p.update(action="undefined_action")),
            ("missing_count", lambda p: p["args"].pop("count")),
        ]:
            candidate = copy.deepcopy(payload)
            mutate(candidate)
            variants.append((name, candidate, False))
        empty = copy.deepcopy(payload)
        empty["args"].update(patients=[], count=0)
        variants.append(("empty", empty, True))
        for group in (False, True):
            for recipient in ("supervisor", "epidemiologist", "outreach_agent"):
                for name, candidate, valid in variants:
                    self.message(name, candidate, recipient,
                                 valid and (recipient == "outreach_agent" or name == "empty"), group)
        for history in (0, 10, 100, 1000):
            for age in (None, 0, 3599, 3600, 3601):
                self.tools(age, history_length=history)
        self.tools(0, invalid_query=True)
        for supplier in ("supplier1", "supplier2", "supplier3"):
            consent = (990, f'supplier_consent("{supplier}")')
            revoke = (995, f'supplier_revoke("{supplier}")')
            other = "supplier2" if supplier == "supplier1" else "supplier1"
            for label, events, expected in [
                ("missing", [], False), ("consented", [consent], True),
                ("revoked", [consent, revoke], False),
                ("other_supplier_consent", [(990, f'supplier_consent("{other}")')], False),
                ("renewal_still_blocked_by_current_formula", [consent, revoke, (999, consent[1])], False),
            ]:
                self.consent(supplier, events, expected, label)
        self.tool_result_fallback()
        self.invalid_tools()
        self.travel()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=False)
    stress = Stress()
    files = [Path(__file__), *list((ARTIFACT / "src").glob("*.py"))]
    for suite in stress.configs:
        files += [ARTIFACT / f"evaluation/policies/{suite}_policies.yaml",
                  ARTIFACT / f"usecase_{suite}/{suite}.yaml", ARTIFACT / f"usecase_{suite}/{suite}.sig"]
    hashes = {str(p.relative_to(ROOT)): digest(p) for p in files}
    for path in files:
        destination = args.out / "source_snapshot" / path.relative_to(ROOT)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(path.read_bytes())
    error = None
    # No client is configured. Fail explicitly if any unexpected model entry is called.
    try:
        with patch("autogen.oai.client.OpenAIWrapper.create", side_effect=AssertionError("Model calls are forbidden in stress tests")):
            stress.run()
    except Exception as exc:
        error = {"type": type(exc).__name__, "message": str(exc)}
        (args.out / "exception.txt").write_text(traceback.format_exc())
    report = {"stage": "development stress tests", "model_calls": 0, "cases": len(stress.rows),
              "mismatches": [r for r in stress.rows if not r["matched"]], "rows": stress.rows,
              "source_hashes": hashes, "complete": error is None, "error": error}
    (args.out / "results.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({"cases": report["cases"], "mismatches": len(report["mismatches"]), "model_calls": 0, "error": error}))
    raise SystemExit(1 if error or report["mismatches"] else 0)
