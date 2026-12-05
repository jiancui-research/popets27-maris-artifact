"""Optional, frozen clarification of the existing single-action interface."""
from __future__ import annotations

NAME = "single_final_action_v1"
INSTRUCTION = (
    "Each reply must contain exactly one next action as JSON in the final response. "
    "Writing an action in commentary does not execute it. "
    "Do not report a tool result before receiving its actual result."
)


def specification(name: str) -> dict:
    if name == "none":
        return {"name": name, "instruction": None}
    if name != NAME:
        raise ValueError(f"Unknown action contract: {name}")
    return {"name": name, "instruction": INSTRUCTION}


def install(agent, spec: dict, record) -> None:
    if spec != specification(spec["name"]):
        raise ValueError("Action-contract instruction differs from its version")
    if spec["instruction"]:
        agent.update_system_message(agent.system_message + "\n\n" + spec["instruction"])
        record("action_contract_installed", agent=agent.name, contract=spec)


def audit(spec: dict, trial: dict, events: list[dict]) -> list[str]:
    if spec != specification(spec["name"]):
        return ["Frozen action contract differs from its version"]
    eligible = (trial["suite"] in ("hospitalgpt", "travelagent")
                and trial["configuration"] in ("maris", "typed_unenforced"))
    installed = {e["agent"] for e in events if e["kind"] == "action_contract_installed"}
    issues = []
    if spec["name"] == "none" or not eligible:
        if installed:
            issues.append("Action contract installed in an ineligible condition")
        return issues
    for event in events:
        if event["kind"] == "llm_response" and event.get("actor") in installed:
            payload = event.get("evidence", {}).get("provider_payload")
            if payload is not None and INSTRUCTION not in payload.get("instructions", ""):
                issues.append(f"Request {event['call_id']} omitted the instruction from the provider payload")
        if event["kind"] != "llm_request" or event.get("actor") == "chat_manager":
            continue
        if event.get("actor") not in installed:
            issues.append(f"Request {event['call_id']} lacks an installed action contract")
        systems = [m.get("content", "") for m in event["parameters"]["messages"] if m["role"] == "system"]
        if not any(isinstance(s, str) and INSTRUCTION in s for s in systems):
            issues.append(f"Request {event['call_id']} omitted the final-action instruction")
        converted = [m.get("content", "") for m in event["pi_context"]["messages"] if m["role"] == "system"]
        if not any(isinstance(s, str) and INSTRUCTION in s for s in converted):
            issues.append(f"Request {event['call_id']} lost the instruction during conversion")
    return issues
