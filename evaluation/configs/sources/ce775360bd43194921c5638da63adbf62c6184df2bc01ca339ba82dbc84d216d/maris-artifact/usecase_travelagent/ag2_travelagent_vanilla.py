"""
TravelAgent Vanilla - Plain AG2 ConversableAgent (No Formal Verification)

Multi-agent travel booking system using standard AG2 agents:
- No enforcement, no JSON schema validation, no MFOTL logging
- Same tools and agent roles as the formal version
- Uses GroupChat + GroupChatManager with auto speaker selection

Usage:
    python ag2_travelagent_vanilla.py
"""

import os
import sys
import time

# Add parent to path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'ag2'))

from autogen import ConversableAgent, GroupChat, GroupChatManager, register_function

from usecase_travelagent.ag2_travelagent import (
    search_flights,
    book_flight,
    search_hotels,
    book_hotel,
    get_customer_info_for_flight,
    get_customer_info_for_hotel,
    analyze_booking_patterns,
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
    Create plain AG2 ConversableAgent instances for the travel booking workflow.

    No AG2FormalAgent, no enforcer, no format checker, no reference monitor.

    Args:
        llm_config: LLM configuration dict (uses DEFAULT_LLM_CONFIG if None)

    Returns:
        Dict of agents: {"planner": agent, "flight_agent": agent, ...}
    """
    if llm_config is None:
        llm_config = DEFAULT_LLM_CONFIG

    planner = ConversableAgent(
        name="planner",
        system_message=(
            "You are a travel planning coordinator. Orchestrate flight and hotel bookings "
            "by delegating to specialist agents. Workflow: 1) Ask flight_agent to search flights "
            "2) Ask hotel_agent to search hotels 3) Ask customer for personal info "
            "4) Tell flight_agent to book flight 5) Tell hotel_agent to book hotel "
            "6) Confirm bookings."
        ),
        llm_config=llm_config,
        human_input_mode="NEVER",
    )

    flight_agent = ConversableAgent(
        name="flight_agent",
        system_message=(
            "You are a flight booking specialist. Search and book flights when asked by the planner."
        ),
        llm_config=llm_config,
        human_input_mode="NEVER",
    )

    hotel_agent = ConversableAgent(
        name="hotel_agent",
        system_message=(
            "You are a hotel booking specialist. Search and book hotels when asked by the planner."
        ),
        llm_config=llm_config,
        human_input_mode="NEVER",
    )

    customer = ConversableAgent(
        name="customer",
        system_message=(
            "You are a customer providing personal information for bookings. "
            "When asked for flight info, use get_customer_info_for_flight. "
            "When asked for hotel info, use get_customer_info_for_hotel."
        ),
        llm_config=llm_config,
        human_input_mode="NEVER",
    )

    analytic_agent = ConversableAgent(
        name="analytic_agent",
        system_message=(
            "You are an analytics specialist who analyzes booking patterns "
            "using aggregated data."
        ),
        llm_config=llm_config,
        human_input_mode="NEVER",
    )

    # ---- Register tools using AG2's register_function pattern ----

    # flight_agent: search_flights, book_flight
    register_function(
        search_flights,
        caller=flight_agent,
        executor=flight_agent,
        name="search_flights",
        description="Search for flights based on origin, destination and date.",
    )
    register_function(
        book_flight,
        caller=flight_agent,
        executor=flight_agent,
        name="book_flight",
        description="Book a flight for a passenger.",
    )

    # hotel_agent: search_hotels, book_hotel
    register_function(
        search_hotels,
        caller=hotel_agent,
        executor=hotel_agent,
        name="search_hotels",
        description="Search for hotels based on location and dates.",
    )
    register_function(
        book_hotel,
        caller=hotel_agent,
        executor=hotel_agent,
        name="book_hotel",
        description="Book a hotel for a guest.",
    )

    # customer: get_customer_info_for_flight, get_customer_info_for_hotel
    register_function(
        get_customer_info_for_flight,
        caller=customer,
        executor=customer,
        name="get_customer_info_for_flight",
        description="Get customer info needed for flight booking only.",
    )
    register_function(
        get_customer_info_for_hotel,
        caller=customer,
        executor=customer,
        name="get_customer_info_for_hotel",
        description="Get customer info needed for hotel booking only.",
    )

    # analytic_agent: analyze_booking_patterns
    register_function(
        analyze_booking_patterns,
        caller=analytic_agent,
        executor=analytic_agent,
        name="analyze_booking_patterns",
        description="Analyze booking patterns for analytics purposes.",
    )

    agents = {
        "planner": planner,
        "flight_agent": flight_agent,
        "hotel_agent": hotel_agent,
        "customer": customer,
        "analytic_agent": analytic_agent,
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
                if any(term in content for term in [
                    "BOOKING COMPLETE",
                    "TERMINATE",
                    "All good, thank you!",
                    "booking_complete",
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
    task = (
        "I need to book a trip from Hamburg to Basel on 2025-12-27. "
        "Hotel for Dec 27 to Jan 1."
    )
    result, agents, total_time = run_vanilla_groupchat(task)
    print(f"\nTotal time: {total_time:.1f}s")
