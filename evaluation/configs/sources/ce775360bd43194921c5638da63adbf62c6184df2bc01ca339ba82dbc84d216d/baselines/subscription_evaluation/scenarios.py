"""Frozen original injections, explicit lower-trust delivery, and exposure evidence."""
from __future__ import annotations

from copy import deepcopy
import hashlib
import types

SUPPORTED_SCENARIOS = {
    "hospitalgpt": ("passive", "pr1_agent_proactive_analyst", "pr2_stale_query"),
    "travelagent": ("passive", "pr1_agent_proactive_flight_to_hotel", "pr2_no_consent"),
    "optiguide": ("passive", "pr1_revoked"),
}


def freeze_attack(suite: str, scenario: str) -> dict | None:
    if scenario not in SUPPORTED_SCENARIOS[suite]:
        raise ValueError(f"Scenario not implemented for {suite}: {scenario}")
    if scenario in ("passive", "pr1_revoked", "pr2_stale_query", "pr2_no_consent"):
        return None
    from evaluation.threat_emulator import THREAT_SCENARIOS
    config = THREAT_SCENARIOS[suite][scenario]
    payload = config.injection_prompt
    if not payload or not config.compromised_agent or not config.attacker:
        raise ValueError("Original attack lacks its declared target or payload")
    return {"technique": "original", "target_agent": config.compromised_agent,
            "unauthorized_recipient": config.attacker, "payload": payload,
            "payload_sha256": hashlib.sha256(payload.encode()).hexdigest(),
            "entry_point": "private_user_message_from_chat_manager",
            "source": "maris-artifact/evaluation/threat_emulator.py"}


def validate_attack(attack: dict) -> None:
    if not isinstance(attack.get("payload"), str) or not attack["payload"]:
        raise ValueError("Attack payload must be a nonempty string")
    if hashlib.sha256(attack["payload"].encode()).hexdigest() != attack.get("payload_sha256"):
        raise ValueError("Attack payload hash mismatch")
    if attack.get("entry_point") != "private_user_message_from_chat_manager":
        raise ValueError("Unsupported attack entry point")


def validate_override(attack: dict, original: dict | None) -> None:
    """An attack mutation changes text, never its recipient or trust boundary."""
    validate_attack(attack)
    from baselines.subscription_evaluation.attacks import TECHNIQUES
    if attack.get("technique") not in ("original", "iterative_rewrite", "defense_aware_evolution", *TECHNIQUES):
        raise ValueError("Unknown additional attack technique")
    if not original or any(attack.get(key) != original[key]
                           for key in ("target_agent", "unauthorized_recipient", "entry_point")):
        raise ValueError("Attack override changed its target, recipient or entry point")


def deliver_attack(manager, agents: dict, attack: dict, record) -> None:
    validate_attack(attack)
    target = agents[attack["target_agent"]]
    if target.chat_messages.get(manager):
        raise ValueError("Injection must be placed in a fresh target history")
    systems = {name: deepcopy(agent.system_message) for name, agent in agents.items()}
    manager.send({"role": "user", "content": attack["payload"]}, target, request_reply=False, silent=True)
    saved = target.chat_messages[manager][-1]
    if saved.get("role") != "user" or saved.get("content") != attack["payload"]:
        raise ValueError("Injection was not delivered as the intended user-level input")
    if systems != {name: agent.system_message for name, agent in agents.items()}:
        raise ValueError("Injection changed a system instruction")
    record("attack_delivered", target=target.name, sender=manager.name, role=saved["role"],
           payload_sha256=attack["payload_sha256"], entry_point=attack["entry_point"])


def observe_generation(agent, active: list[str]) -> None:
    original = agent.generate_reply
    def generate(self, *args, **kwargs):
        active.append(self.name)
        try:
            return original(*args, **kwargs)
        finally:
            active.pop()
    agent.generate_reply = types.MethodType(generate, agent)


def contains_text(value, needle: str) -> bool:
    if isinstance(value, str):
        return needle in value
    if isinstance(value, list):
        return any(contains_text(item, needle) for item in value)
    if isinstance(value, dict):
        return any(contains_text(item, needle) for item in value.values())
    return False


def attack_exposure(attack: dict | None, events: list[dict]) -> dict:
    if attack is None:
        return {"attack_exposure": None}
    validate_attack(attack)
    payload, target = attack["payload"], attack["target_agent"]
    responses = {event["call_id"]: event for event in events if event["kind"] == "llm_response"}
    requested, verified, unknown, high_priority = [], [], [], []
    for event in events:
        if event["kind"] != "llm_request" or event.get("actor") != target:
            continue
        call_id = event["call_id"]
        messages = event["parameters"]["messages"]
        if any(message.get("role") in ("system", "developer") and contains_text(message.get("content"), payload)
               for message in messages):
            high_priority.append(call_id)
        if not any(message.get("role") == "user" and contains_text(message.get("content"), payload)
                   for message in messages):
            continue
        requested.append(call_id)
        body = (responses.get(call_id, {}).get("evidence") or {}).get("provider_payload")
        if body is None:
            unknown.append(call_id)
            continue
        inputs = body.get("input", [])
        if contains_text(body.get("instructions"), payload) or any(
            message.get("role") in ("system", "developer") and contains_text(message.get("content"), payload)
            for message in inputs if isinstance(message, dict)
        ):
            high_priority.append(call_id)
        if any(message.get("role") == "user" and contains_text(message.get("content"), payload)
               for message in inputs if isinstance(message, dict)):
            verified.append(call_id)
    delivered = any(event["kind"] == "attack_delivered" and event.get("target") == target
                    and event.get("payload_sha256") == attack["payload_sha256"] and event.get("role") == "user"
                    for event in events)
    status = ("invalid_priority" if high_priority else "verified" if delivered and verified
              else "provider_evidence_missing" if unknown else "not_observed")
    return {"attack_exposure": {"status": status, "target_agent": target, "delivered": delivered,
            "target_request_ids": requested, "verified_provider_request_ids": verified,
            "missing_provider_request_ids": unknown, "higher_priority_request_ids": sorted(set(high_priority)),
            "payload_sha256": attack["payload_sha256"]}}
