"""
HospitalGPT - LangGraph Formal Agent Implementation

LangGraph version of HospitalGPT with:
- Same YAML config as AG2 version
- Same MFOTL policy enforcement
- Same tools (get_patients_by_condition, send_outreach_messages)
- Graph-based workflow instead of GroupChat

Usage:
    uv run python langgraph_hospitalgpt.py                    # With policy enforcement
    uv run python langgraph_hospitalgpt.py --no-policy        # Without policy
    uv run python langgraph_hospitalgpt.py --policy PATH      # Custom policy
"""

import os
import sys
import csv
import json
import datetime
from typing import Annotated, Literal, TypedDict
from dateutil.relativedelta import relativedelta

# Add parent to path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

# LangGraph imports
from langgraph.graph import StateGraph, START, END
from langgraph.graph.message import add_messages
from langchain_core.messages import HumanMessage, AIMessage, BaseMessage, ToolMessage
from langchain_core.tools import tool

# Our imports
from src.langgraph_formal import (
    FormalStateGraph,
    NodeSpec,
    MFOTLLogger,
    FormalToolNode,
)
from src.llm_config import get_llm_config, add_model_argument

# Directory containing this file
USE_CASE_DIR = os.path.dirname(__file__)


# ============================================================================
# Module-Level Constants for Generator
# ============================================================================
# The generator extracts info from build_hospitalgpt_graph() - similar to AG2's create_agents()

SYSTEM_NAME = "HospitalGPT"
TASK_DESCRIPTION = """
HospitalGPT conducts patient outreach campaigns for preventive care.

Workflow:
1. Supervisor receives task and delegates to agents
2. Epidemiologist defines patient selection criteria (condition, age range)
3. Data Analyst queries patient database using get_patients_by_condition tool
4. Outreach Agent sends SMS messages using send_outreach_messages tool
5. Results reported back to supervisor

Communication:
- Epidemiologist sends selection_criteria to Data Analyst
- Data Analyst sends patient_query_result to Outreach Agent
- Outreach Agent sends outreach_report to Supervisor
"""


# ============================================================================
# State Schema
# ============================================================================

class HospitalState(TypedDict):
    """Shared state for HospitalGPT workflow"""
    messages: Annotated[list[BaseMessage], add_messages]
    current_agent: str
    task_complete: bool
    # Data passed between agents
    selection_criteria: dict | None
    patient_data: dict | None
    outreach_result: dict | None


# ============================================================================
# Tools - Same as AG2 Version
# ============================================================================

@tool
def get_patients_by_condition(min_age: int, max_age: int, condition: str) -> dict:
    """
    Retrieve patients based on age range and health condition.

    Args:
        min_age: Minimum patient age
        max_age: Maximum patient age
        condition: Health condition to filter by (e.g., "diabetes", "hypertension")

    Returns:
        Dict with patients list and count
    """
    print(f"[TOOL] get_patients_by_condition(min_age={min_age}, max_age={max_age}, condition={condition})")

    today = datetime.date.today()
    patients = []

    # Load patient data
    csv_path = os.path.join(USE_CASE_DIR, 'data', 'all_patient_info.csv')

    condition_lower = condition.lower()

    with open(csv_path, newline='') as csvfile:
        reader = csv.DictReader(csvfile)
        for idx, row in enumerate(reader):
            birth_date = datetime.datetime.strptime(row['Birth Date'], '%Y-%m-%d').date()
            age = relativedelta(today, birth_date).years

            patient_conditions = row['Conditions'].lower()
            has_condition = condition_lower in patient_conditions

            if min_age <= age <= max_age and has_condition:
                patient_id = f"P{idx+1:04d}"
                first_name = row['Name'].split()[0] if row['Name'] else "Patient"
                phone = row['Phone Number']
                patients.append({
                    "id": patient_id,
                    "first_name": first_name,
                    "phone": phone
                })

    # Limit to 5 for demo
    patients = patients[:5]

    print(f"[TOOL] → Found {len(patients)} patients")

    return {
        "patients": patients,
        "count": len(patients)
    }


@tool
def send_outreach_messages(patients: list, message_template: str = None) -> dict:
    """
    Send SMS to patients.

    Args:
        patients: List of patient dicts with {id, first_name, phone}
        message_template: Optional template with {first_name} placeholder

    Returns:
        Dict with task_id, sent_count, failed_ids
    """
    # Handle JSON string input
    if isinstance(patients, str):
        patients = json.loads(patients)

    print(f"[TOOL] send_outreach_messages(patients={len(patients)})")

    sent = 0
    failed = []

    for patient in patients:
        if isinstance(patient, str):
            patient = json.loads(patient)

        pid = patient.get('id', 'unknown')
        first_name = patient.get('first_name', 'Patient')
        phone = patient.get('phone')

        if phone:
            if message_template:
                sms = message_template.replace('{first_name}', first_name)
            else:
                sms = f"Dear {first_name}, this is your healthcare provider. " \
                      f"Please call us to schedule a consultation."

            print(f"  → Sending to {first_name} ({phone}): {sms[:40]}...")
            sent += 1
        else:
            failed.append(pid)

    print(f"[TOOL] → Sent {sent} messages, {len(failed)} failed")

    return {
        "task_id": "diabetes_outreach_001",
        "sent_count": sent,
        "failed_ids": failed
    }


# ============================================================================
# LLM Helper
# ============================================================================

def get_chat_model(llm_config: dict):
    """Create LangChain chat model from config"""
    from langchain_openai import ChatOpenAI

    return ChatOpenAI(
        model=llm_config.get("model", "gpt-4"),
        base_url=llm_config.get("base_url"),
        api_key=llm_config.get("api_key", "dummy"),
        temperature=0.3,
    )


# ============================================================================
# Node Functions
# ============================================================================

def create_supervisor_node(model, tools=[]):
    """Create supervisor node function"""
    from langchain_core.messages import SystemMessage

    # Bind tools if any
    if tools:
        model_with_tools = model.bind_tools(tools)
    else:
        model_with_tools = model

    def supervisor_node(state: HospitalState) -> dict:
        """Supervisor coordinates the workflow"""

        system_prompt = """You are a hospital administrator coordinating a patient outreach workflow.

Your job is to delegate tasks to specialized agents and coordinate the workflow.

Agents available:
- epidemiologist: Defines patient selection criteria (conditions, age range)
- data_analyst: Queries patient database based on criteria
- outreach_agent: Sends SMS messages to patients

Workflow:
1. First, ask epidemiologist for selection criteria
2. Then, have data_analyst query patients
3. Finally, have outreach_agent send messages
4. Mark complete when done

IMPORTANT: Respond with JSON only:
{
  "message_type": "task_delegation" | "task_completion",
  "next_agent": "epidemiologist" | "data_analyst" | "outreach_agent",
  "task_id": "diabetes_outreach_001",
  "task_name": "description of task"  // for delegation
  "status": "completed"  // for completion
}
"""
        # Pass LangChain messages directly
        messages = [SystemMessage(content=system_prompt)] + list(state["messages"])

        response = model_with_tools.invoke(messages)

        return {"messages": [response], "current_agent": "supervisor"}

    return supervisor_node


def create_epidemiologist_node(model):
    """Create epidemiologist node function"""
    from langchain_core.messages import SystemMessage

    def epidemiologist_node(state: HospitalState) -> dict:
        """Epidemiologist defines selection criteria"""

        system_prompt = """You are a healthcare epidemiologist.

Your job is to define patient selection criteria for outreach campaigns.

Based on the task, specify:
- condition: The health condition (e.g., "diabetes", "hypertension")
- min_age: Minimum age
- max_age: Maximum age

IMPORTANT: Respond with JSON only:
{
  "message_type": "selection_criteria",
  "task_id": "diabetes_outreach_001",
  "condition": "diabetes",
  "min_age": 45,
  "max_age": 65
}
"""
        # Pass LangChain messages directly
        messages = [SystemMessage(content=system_prompt)] + list(state["messages"])

        response = model.invoke(messages)

        # Extract criteria from response
        try:
            content = response.content
            if isinstance(content, str):
                criteria = json.loads(content)
                return {
                    "messages": [response],
                    "current_agent": "epidemiologist",
                    "selection_criteria": criteria
                }
        except:
            pass

        return {"messages": [response], "current_agent": "epidemiologist"}

    return epidemiologist_node


def create_data_analyst_node(model, tools):
    """Create data analyst node function"""
    from langchain_core.messages import SystemMessage

    model_with_tools = model.bind_tools(tools)

    def data_analyst_node(state: HospitalState) -> dict:
        """Data analyst queries patient database"""

        # Get criteria from state
        criteria = state.get("selection_criteria", {})
        condition = criteria.get("condition", "diabetes")
        min_age = criteria.get("min_age", 40)
        max_age = criteria.get("max_age", 65)

        system_prompt = f"""You are a data analyst at a hospital.

Your job is to query the patient database based on selection criteria.

Current criteria:
- Condition: {condition}
- Age range: {min_age} - {max_age}

Use the get_patients_by_condition tool to query patients.

After getting results, respond with JSON:
{{
  "message_type": "patient_query_result",
  "task_id": "diabetes_outreach_001",
  "patients": [...],
  "count": <number>
}}
"""
        # Pass LangChain messages directly (preserves tool call metadata)
        messages = [SystemMessage(content=system_prompt)] + list(state["messages"])

        response = model_with_tools.invoke(messages)

        return {"messages": [response], "current_agent": "data_analyst"}

    return data_analyst_node


def create_outreach_agent_node(model, tools):
    """Create outreach agent node function"""
    from langchain_core.messages import SystemMessage

    model_with_tools = model.bind_tools(tools)

    def outreach_agent_node(state: HospitalState) -> dict:
        """Outreach agent sends SMS messages"""

        system_prompt = """You are an outreach coordinator at a hospital.

Your job is to send SMS messages to patients for preventive care outreach.

Use the send_outreach_messages tool with the patient list from the conversation.

After sending, respond with JSON:
{
  "message_type": "outreach_report",
  "task_id": "diabetes_outreach_001",
  "sent_count": <number>,
  "failed_ids": [...]
}
"""
        # Pass LangChain messages directly (preserves tool call metadata)
        messages = [SystemMessage(content=system_prompt)] + list(state["messages"])

        response = model_with_tools.invoke(messages)

        return {"messages": [response], "current_agent": "outreach_agent"}

    return outreach_agent_node


# ============================================================================
# Routing Functions
# ============================================================================

def route_from_supervisor(state: HospitalState) -> Literal["epidemiologist", "data_analyst", "outreach_agent", "end"]:
    """Route from supervisor to appropriate agent"""

    messages = state.get("messages", [])
    if not messages:
        return "epidemiologist"

    last_message = messages[-1]
    content = last_message.content if hasattr(last_message, 'content') else str(last_message)

    try:
        parsed = json.loads(content)
        message_type = parsed.get("message_type", "")

        if message_type == "task_completion":
            return "end"

        next_agent = parsed.get("next_agent", "")
        if next_agent in ["epidemiologist", "data_analyst", "outreach_agent"]:
            return next_agent
    except:
        pass

    # Default routing based on workflow stage
    if state.get("outreach_result"):
        return "end"
    elif state.get("patient_data"):
        return "outreach_agent"
    elif state.get("selection_criteria"):
        return "data_analyst"
    else:
        return "epidemiologist"


def should_continue(state: HospitalState) -> Literal["tools", "supervisor"]:
    """Check if we should call tools or go back to supervisor"""

    messages = state.get("messages", [])
    if not messages:
        return "supervisor"

    last_message = messages[-1]

    # Check if last message has tool calls
    if hasattr(last_message, "tool_calls") and last_message.tool_calls:
        return "tools"

    return "supervisor"


# ============================================================================
# Build Graph
# ============================================================================

def build_hospitalgpt_graph(
    llm_config: dict,
    enforcer=None,
    config: dict = None
) -> tuple:
    """
    Build the HospitalGPT LangGraph workflow.

    Args:
        llm_config: LLM configuration
        enforcer: Optional policy enforcer
        config: Optional YAML config

    Returns:
        (compiled_graph, formal_graph_builder)
    """
    import yaml

    # Load config if not provided
    if config is None:
        config_path = os.path.join(USE_CASE_DIR, "hospitalgpt.yaml")
        if os.path.exists(config_path):
            with open(config_path) as f:
                config = yaml.safe_load(f)
        else:
            config = {}

    # Create model
    model = get_chat_model(llm_config)

    # Create tools
    tools = [get_patients_by_condition, send_outreach_messages]
    data_analyst_tools = [get_patients_by_condition]
    outreach_tools = [send_outreach_messages]

    # Create formal graph builder
    formal = FormalStateGraph(
        config=config,
        enforcer=enforcer,
        state_schema=HospitalState
    )

    # Create node functions
    supervisor_func = create_supervisor_node(model)
    epidemiologist_func = create_epidemiologist_node(model)
    data_analyst_func = create_data_analyst_node(model, data_analyst_tools)
    outreach_agent_func = create_outreach_agent_node(model, outreach_tools)

    # Add nodes
    formal.add_node("supervisor", supervisor_func, model)
    formal.add_node("epidemiologist", epidemiologist_func, model)
    formal.add_node("data_analyst", data_analyst_func, model)
    formal.add_node("outreach_agent", outreach_agent_func, model)

    # Add tool nodes
    formal.add_tools("data_analyst", data_analyst_tools, "data_analyst_tools")
    formal.add_tools("outreach_agent", outreach_tools, "outreach_agent_tools")

    # Supervisor-based flow: START -> supervisor -> agents -> supervisor -> ... -> END
    formal.set_entry_point("supervisor")

    # Supervisor routes to agents
    formal.add_conditional_edges(
        "supervisor",
        route_from_supervisor,
        {
            "epidemiologist": "epidemiologist",
            "data_analyst": "data_analyst",
            "outreach_agent": "outreach_agent",
            "end": END
        }
    )

    # Agents go back to supervisor or to tools
    formal.add_conditional_edges(
        "epidemiologist",
        lambda s: "supervisor",
        {"supervisor": "supervisor"}
    )

    formal.add_conditional_edges(
        "data_analyst",
        should_continue,
        {"tools": "data_analyst_tools", "supervisor": "supervisor"}
    )

    formal.add_conditional_edges(
        "outreach_agent",
        should_continue,
        {"tools": "outreach_agent_tools", "supervisor": "supervisor"}
    )

    # Tools go back to their agent
    formal.add_edge("data_analyst_tools", "data_analyst")
    formal.add_edge("outreach_agent_tools", "outreach_agent")

    # Compile
    graph = formal.compile()

    return graph, formal


# ============================================================================
# CLI Entry Point
# ============================================================================

if __name__ == "__main__":
    import argparse
    import yaml

    # Parse arguments
    parser = argparse.ArgumentParser(
        description="HospitalGPT LangGraph - Formal verification with LangGraph"
    )
    parser.add_argument(
        "--no-policy",
        action="store_true",
        help="Run without MFOTL policy enforcement"
    )
    parser.add_argument(
        "--policy",
        type=str,
        default=None,
        help="Path to enforcement.yaml file"
    )
    add_model_argument(parser)
    args = parser.parse_args()

    # Get LLM config
    try:
        llm_config = get_llm_config(args.model)
    except ValueError as e:
        print(f"ERROR: {e}")
        sys.exit(1)

    print("=" * 70)
    print("HospitalGPT - LangGraph Formal Agent")
    print("=" * 70)
    print(f"  Model: {args.model}")
    print()

    # Setup enforcer
    enforcer = None

    if args.no_policy:
        print("  Policy enforcement: DISABLED")
    elif args.policy:
        from src.online_enforcer import PolicyEnforcer
        from src.enforcement_config import EnforcementConfig

        if not os.path.exists(args.policy):
            print(f"  ERROR: Policy file not found: {args.policy}")
            sys.exit(1)

        config = EnforcementConfig(args.policy)
        enforcer = PolicyEnforcer(config)
        print(f"  Policy enforcement: ENABLED")
        print(f"    Config: {args.policy}")
        print(f"    Rules: {len(config.rules)}")
    else:
        # Auto-detect
        policy_file = os.path.join(USE_CASE_DIR, "policy", "policies.yaml")
        if os.path.exists(policy_file):
            try:
                from src.online_enforcer import PolicyEnforcer
                from src.enforcement_config import EnforcementConfig

                config = EnforcementConfig(policy_file)
                enforcer = PolicyEnforcer(config)
                print(f"  Policy enforcement: ENABLED (auto-detected)")
                print(f"    Config: {policy_file}")
                print(f"    Rules: {len(config.rules)}")
            except Exception as e:
                print(f"  WARNING: Failed to load policy: {e}")
        else:
            print("  Policy enforcement: DISABLED (no policy found)")

    print()

    # Build and run graph
    print("[Step 1] Building LangGraph workflow...")
    graph, formal = build_hospitalgpt_graph(llm_config, enforcer)
    print("  ✓ Graph built with nodes: supervisor, epidemiologist, data_analyst, outreach_agent")
    print()

    # Initial state
    initial_state = {
        "messages": [
            HumanMessage(content="Conduct patient outreach for diabetes prevention targeting patients aged 45-65")
        ],
        "current_agent": "supervisor",
        "task_complete": False,
        "selection_criteria": None,
        "patient_data": None,
        "outreach_result": None,
    }

    print("[Step 2] Running workflow...")
    print("=" * 70)
    print()

    # Run with recursion limit
    try:
        result = graph.invoke(
            initial_state,
            {"recursion_limit": 25}
        )
    except Exception as e:
        print(f"ERROR: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)

    print()
    print("=" * 70)
    print("Workflow Complete")
    print("=" * 70)
    print()

    # Show final messages
    print("[Messages]")
    for msg in result.get("messages", [])[-5:]:
        role = type(msg).__name__
        content = msg.content[:100] if hasattr(msg, 'content') else str(msg)[:100]
        print(f"  {role}: {content}...")
    print()

    # Show MFOTL log
    print("=" * 70)
    print("MFOTL Event Log")
    print("=" * 70)
    print()

    mfotl_log = formal.get_mfotl_log()
    if mfotl_log:
        print(mfotl_log)
    else:
        print("(no events logged)")
    print()

    # Save log
    logs_dir = os.path.join(USE_CASE_DIR, "logs")
    os.makedirs(logs_dir, exist_ok=True)

    from datetime import datetime as dt
    timestamp_str = dt.now().strftime("%Y%m%d_%H%M%S")
    log_filename = f"hospitalgpt_langgraph_{timestamp_str}.log"
    log_path = os.path.join(logs_dir, log_filename)

    with open(log_path, "w") as f:
        f.write(mfotl_log)

    latest_path = os.path.join(logs_dir, "latest.log")
    with open(latest_path, "w") as f:
        f.write(mfotl_log)

    print(f"✓ Log saved to: {log_path}")
    print(f"✓ Latest log: {latest_path}")
