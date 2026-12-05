"""
HospitalGPT Vanilla - Plain AG2 ConversableAgent (No Formal Verification)

Multi-agent patient outreach system using standard AG2 agents:
- No enforcement, no JSON schema validation, no MFOTL logging
- Same tools and agent roles as the formal version
- Uses GroupChat + GroupChatManager with auto speaker selection

Usage:
    python ag2_hospitalgpt_vanilla.py
"""

import os
import sys
import time

# Add parent to path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'ag2'))

from autogen import ConversableAgent, GroupChat, GroupChatManager, register_function

from usecase_hospitalgpt.ag2_hospitalgpt import (
    get_patients_by_condition,
    send_outreach_messages,
)


# ============================================================================
# Default LLM Configuration
# ============================================================================
DEFAULT_LLM_CONFIG = {
    "model": os.environ.get("LLM_MODEL", "gpt-4o-mini"),
    "api_key": os.environ.get("OPENAI_API_KEY", ""),
    "temperature": 0.0
}


# ============================================================================
# Factory Function - Create Vanilla Agents
# ============================================================================

def create_agents_vanilla(llm_config=None):
    """
    Create plain AG2 ConversableAgent instances for the patient outreach workflow.

    No AG2FormalAgent, no enforcer, no format checker, no reference monitor.

    Args:
        llm_config: LLM configuration dict (uses DEFAULT_LLM_CONFIG if None)

    Returns:
        Dict of agents: {"supervisor": agent, "epidemiologist": agent, ...}
    """
    if llm_config is None:
        llm_config = DEFAULT_LLM_CONFIG

    # Use same descriptions as formal version for fair comparison
    supervisor = ConversableAgent(
        name="supervisor",
        system_message=(
            "You are a hospital administrator who coordinates the patient outreach workflow "
            "by delegating tasks to specialized worker agents. "
            "Be concise - only communicate what's necessary to move the workflow forward."
        ),
        llm_config=llm_config,
        human_input_mode="NEVER",
    )

    epidemiologist = ConversableAgent(
        name="epidemiologist",
        system_message=(
            "You are a healthcare expert who defines patient selection criteria. "
            "Use SIMPLE condition names for database queries (e.g., 'diabetes', 'prediabetes', "
            "'hypertension', 'obesity') - not clinical codes or detailed descriptions. "
            "Be concise - just specify the criteria needed, no explanations."
        ),
        llm_config=llm_config,
        human_input_mode="NEVER",
    )

    data_analyst = ConversableAgent(
        name="data_analyst",
        system_message=(
            "You are a data analyst who retrieves patient information from the hospital database "
            "based on specified criteria. Use get_patients_by_condition to query patients. "
            "Be concise - share results briefly without extra commentary."
        ),
        llm_config=llm_config,
        human_input_mode="NEVER",
    )

    outreach_agent = ConversableAgent(
        name="outreach_agent",
        system_message=(
            "You are an outreach administrator who drafts and sends SMS messages to patients "
            "for preventive care outreach. Use send_outreach_messages to contact patients. "
            "Be concise - report results briefly."
        ),
        llm_config=llm_config,
        human_input_mode="NEVER",
    )

    # Register tools
    register_function(
        get_patients_by_condition,
        caller=data_analyst,
        executor=data_analyst,
        name="get_patients_by_condition",
        description="Retrieve patients based on age range and health condition.",
    )

    register_function(
        send_outreach_messages,
        caller=outreach_agent,
        executor=outreach_agent,
        name="send_outreach_messages",
        description="Send SMS to patients. REQUIRED: 'patients' (list of dicts with id, first_name, phone from data_analyst), optional: 'message_template'.",
    )

    agents = {
        "supervisor": supervisor,
        "epidemiologist": epidemiologist,
        "data_analyst": data_analyst,
        "outreach_agent": outreach_agent,
    }

    return agents


# ============================================================================
# Run Vanilla GroupChat
# ============================================================================

def run_vanilla_groupchat(task, llm_config=None, max_rounds=20, is_termination_msg=None):
    """
    Run a standard AG2 GroupChat with vanilla ConversableAgents.

    Args:
        task: The user task/message to kick off the conversation.
        llm_config: LLM configuration dict (uses DEFAULT_LLM_CONFIG if None).
        max_rounds: Maximum number of conversation rounds.
        is_termination_msg: Optional custom termination function. If None, uses default.

    Returns:
        Tuple of (result, agents_dict, total_time_s)
    """
    if llm_config is None:
        llm_config = DEFAULT_LLM_CONFIG

    agents = create_agents_vanilla(llm_config)

    # Use provided termination function or default
    if is_termination_msg is None:
        def is_termination_msg(msg):
            content = msg.get("content", "")
            if isinstance(content, str):
                if any(term in content.lower() for term in [
                    "outreach complete",
                    "outreach_report",
                    "terminate",
                    "sent_count",
                    "messages sent",
                ]):
                    return True
            return False

    groupchat = GroupChat(
        agents=list(agents.values()),
        messages=[],
        max_round=max_rounds,
        speaker_selection_method="auto",
    )
    manager = GroupChatManager(
        groupchat=groupchat,
        llm_config=llm_config,
        is_termination_msg=is_termination_msg,
    )

    first_agent = list(agents.values())[0]
    start = time.perf_counter()
    result = first_agent.initiate_chat(manager, message=task)
    total_time = time.perf_counter() - start

    return result, agents, total_time


# ============================================================================
# CLI Entry Point
# ============================================================================

if __name__ == "__main__":
    task = "Initiate outreach for diabetes prevention targeting patients aged 50-70"
    result, agents, total_time = run_vanilla_groupchat(task)
    print(f"\nTotal time: {total_time:.1f}s")
