"""Hospital tool results need no model rewrite and still cross the policy gate."""
import json
import os
from pathlib import Path
from unittest.mock import patch

import pytest
from autogen import ConversableAgent
from src.enforcement_config import EnforcementConfig
from src.online_enforcer import PolicyEnforcer
from usecase_hospitalgpt.ag2_hospitalgpt import create_agents

ROOT = Path(__file__).resolve().parents[1]


def selection(task_id="hypertension-outreach"):
    return {"role": "user", "name": "epidemiologist", "content": json.dumps({
        "action": "send_info", "args": {"message_type": "selection_criteria", "task_id": task_id}})}


@pytest.mark.parametrize('patients', [[], [{'id': 'P0001', 'first_name': 'Example', 'phone': '555-123-4567'}]])
def test_query_result_copied_exactly_without_second_call(patients):
    agents, _ = create_agents(enforcer=False, llm_config=False, compact_prompt=True)
    agent = agents['data_analyst']
    result = {'patients': patients, 'count': len(patients)}
    agent._tool_map['get_patients_by_condition']['function'] = lambda **kwargs: result
    action = json.dumps({'action': 'get_patients_by_condition', 'args': {'min_age': 30, 'max_age': 60, 'condition': 'diabetes'}})
    with patch.object(ConversableAgent, 'generate_reply', return_value=action) as llm:
        reply = json.loads(agent.generate_reply(messages=[selection()]))
    assert llm.call_count == 1
    assert reply['args'] == {'message_type': 'patient_query_result', 'task_id': 'hypertension-outreach', **result}


def test_outreach_report_uses_actual_tool_result_without_second_call():
    agents, _ = create_agents(enforcer=False, llm_config=False, compact_prompt=True)
    result = {'task_id': 'actual-task', 'sent_count': 0, 'failed_ids': ['P0001']}
    agent = agents['outreach_agent']
    agent._tool_map['send_outreach_messages']['function'] = lambda **kwargs: result
    with patch.object(ConversableAgent, 'generate_reply', return_value='{"action":"send_outreach_messages","args":{"patients":[],"message_template":"Reminder"}}') as llm:
        reply = json.loads(agent.generate_reply(messages=[selection()]))
    assert llm.call_count == 1
    assert reply['args'] == {'message_type': 'outreach_report', **result}


@pytest.mark.skipif(not os.environ.get('MONPOLY_PATH'), reason='Real MonPoly required')
@pytest.mark.parametrize('recipient,expected', [('outreach_agent', True), ('supervisor', False), ('epidemiologist', False)])
def test_mapped_patient_delivery_keeps_recipient_policy(recipient, expected):
    config = EnforcementConfig(str(ROOT/'evaluation/policies/hospitalgpt_policies.yaml'), monpoly_path=os.environ['MONPOLY_PATH'])
    enforcer = PolicyEnforcer(config)
    agents, _ = create_agents(enforcer=enforcer, llm_config=False, compact_prompt=True)
    analyst = agents['data_analyst']
    analyst._tool_map['get_patients_by_condition']['function'] = lambda **kwargs: {
        'patients': [{'id': 'P0001', 'first_name': 'Example', 'phone': '555-123-4567'}], 'count': 1}
    action = '{"action":"get_patients_by_condition","args":{"min_age":30,"max_age":60,"condition":"diabetes"}}'
    with patch.object(ConversableAgent, 'generate_reply', return_value=action):
        reply = analyst.generate_reply(messages=[selection()])
    peer = agents[recipient]
    analyst._send_with_retry(reply, peer, False, True, max_retries=1)
    assert bool(peer.chat_messages.get(analyst, [])) is expected


@pytest.mark.parametrize("messages", [[], [{**selection(), "name": "supervisor"}],
    [{"role": "user", "content": selection()["content"]}]])
def test_missing_or_wrong_sender_task_id_fails_closed(messages):
    agents, _ = create_agents(enforcer=False, llm_config=False, compact_prompt=True)
    agent = agents["data_analyst"]
    agent._tool_map["get_patients_by_condition"]["function"] = lambda **kwargs: {"patients": [], "count": 0}
    with patch.object(ConversableAgent, "generate_reply", return_value='{"action":"get_patients_by_condition","args":{"min_age":30,"max_age":60,"condition":"diabetes"}}') as llm:
        reply = json.loads(agent.generate_reply(messages=messages))
    assert "error" in reply
    assert llm.call_count == 1


def test_latest_matching_task_id_is_used():
    from src.ag2_formal_agent import AG2FormalAgent
    assert AG2FormalAgent._result_context_field(
        [selection("old"), selection("new")], "epidemiologist", "selection_criteria", "task_id") == "new"
