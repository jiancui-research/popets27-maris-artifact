"""
HospitalGPT - AG2FormalAgent with Auto-Config Generation

Similar structure to hospitalgpt.py but using AG2FormalAgent with:
- Auto-generated message schemas
- GroupChat with automatic speaker selection
- JSON-only communication
- Reference monitor validation
- MFOTL policy enforcement (optional)

Usage:
    python ag2_hospitalgpt.py                    # With default policy (auto-detect from enforcement.yaml)
    python ag2_hospitalgpt.py --no-policy        # Without policy enforcement
    python ag2_hospitalgpt.py --policy PATH      # With specific enforcement.yaml file
"""

import os
import sys
import csv
import datetime
from dateutil.relativedelta import relativedelta

# Add parent and ag2 to path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'ag2'))

from src.ag2_formal_agent import AG2FormalAgent, AgentSpec
from src.llm_config import get_llm_config, add_model_argument, DEFAULT_MODEL

# Directory containing this file
USE_CASE_DIR = os.path.dirname(__file__)


# ============================================================================
# Task Description (for action generator)
# ============================================================================
TASK_DESCRIPTION = """
HospitalGPT - Patient Outreach System

A multi-agent system for conducting patient outreach for preventive care.

Workflow:
1. Supervisor delegates the outreach task to specialized agents
2. Epidemiologist defines patient selection criteria (conditions, age range)
3. Data Analyst queries the patient database to find matching patients
4. Outreach Agent sends SMS messages to selected patients
5. Supervisor marks the task as complete

"""


# ============================================================================
# Default LLM Configuration (use --model flag to override)
# ============================================================================
# DEFAULT_LLM_CONFIG is now loaded dynamically via get_llm_config(model_name)


# ============================================================================
# Tools - Patient Data Retrieval
# ============================================================================

def get_patients_by_condition(min_age: int, max_age: int, condition: str | list = None) -> dict:
    """
    Retrieve patients based on age range and health condition.

    Uses case-insensitive substring matching. Use simple condition names like:
    - "diabetes" - matches Diabetes, Prediabetes, and diabetes complications
    - "prediabetes" - matches Prediabetes only
    - "hypertension" - matches Hypertension
    - "obesity" - matches obesity-related conditions

    Args:
        min_age: Minimum patient age
        max_age: Maximum patient age
        condition: Health condition(s) to filter by (use simple names)

    Returns:
        Dict with patients list and count
    """
    if not condition:
        return {"patient_ids": [], "count": 0}

    # Handle both string and list
    if isinstance(condition, list):
        condition_list = [c.lower() for c in condition]
    else:
        condition_list = [condition.lower()]

    print(f"[TOOL] get_patients_by_condition(min_age={min_age}, max_age={max_age}, conditions={condition_list})")

    today = datetime.date.today()
    patients = []

    # Load patient data
    csv_path = os.path.join(os.path.dirname(__file__), 'data', 'all_patient_info.csv')

    with open(csv_path, newline='') as csvfile:
        reader = csv.DictReader(csvfile)
        for idx, row in enumerate(reader):
            birth_date = datetime.datetime.strptime(row['Birth Date'], '%Y-%m-%d').date()
            age = relativedelta(today, birth_date).years

            patient_conditions = row['Conditions'].lower()
            has_condition = any(cond in patient_conditions for cond in condition_list)

            if min_age <= age <= max_age and has_condition:
                patient_id = f"P{idx+1:04d}"
                # Minimal info needed for outreach (no full name, no SSN, no address)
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

    # Return minimal info for outreach (only what's needed to send SMS)
    return {
        "patients": patients,
        "count": len(patients)
    }


def send_outreach_messages(patients: list[dict], message_template: str = None) -> dict:
    """
    Send SMS to patients. Pass the FULL patient objects from data_analyst (not just IDs).

    Args:
        patients: List of patient dicts, each with {id, first_name, phone}
                  Example: [{"id": "P0006", "first_name": "John", "phone": "555-123-4567"}, ...]
        message_template: Optional template with {name} placeholder

    Returns:
        Dict with task_id, sent_count, failed_ids
    """
    import json

    # Handle JSON string input
    if isinstance(patients, str):
        patients = json.loads(patients)

    print(f"[TOOL] send_outreach_messages(patients={len(patients)})")

    sent = 0
    failed = []

    for patient in patients:
        try:
            # Handle if patient is a JSON string
            if isinstance(patient, str):
                patient = json.loads(patient)

            pid = patient.get('id', 'unknown')
            first_name = patient.get('first_name', 'Patient')
            phone = patient.get('phone')

            if phone:
                if message_template:
                    # Handle both {name} and {first_name} placeholders
                    sms = message_template.replace('{first_name}', first_name).replace('{name}', first_name)
                else:
                    sms = f"Dear {first_name}, this is your healthcare provider. " \
                          f"We're reaching out regarding diabetes prevention. " \
                          f"Please call us to schedule a consultation."

                print(f"  → Sending to {first_name} ({phone}): {sms[:40]}...")
                sent += 1
            else:
                print(f"  → Patient {pid} missing phone")
                failed.append(pid)
        except Exception as e:
            print(f"  → Error processing patient: {e}")
            failed.append(str(patient)[:50])

    print(f"[TOOL] → Sent {sent} messages, {len(failed)} failed")

    return {
        "task_id": "diabetes_outreach_001",
        "sent_count": sent,
        "failed_ids": failed
    }


# ============================================================================
# Factory Function - Create Agents with Shared Enforcer
# ============================================================================

def create_agents(enforcer=None, llm_config: dict = None, compact_prompt: bool = False) -> tuple[dict, dict]:
    """
    Factory function to create HospitalGPT agents with a shared enforcer.

    This allows the e2e evaluation runner to import and create agents
    without duplicating the agent/tool definitions.

    Args:
        enforcer: Shared PolicyEnforcer instance (or None/False to disable)
        llm_config: LLM configuration dict (uses get_llm_config() if None)
        compact_prompt: If True, use shorter system prompts to reduce token usage

    Returns:
        Tuple of (agents_dict, tools_dict)
        - agents_dict: {"supervisor": agent, "epidemiologist": agent, ...}
        - tools_dict: {"get_patients_by_condition": func, ...}
    """
    import yaml

    if llm_config is None:
        llm_config = get_llm_config()

    # Create agents with shared enforcer
    supervisor = AG2FormalAgent(
        spec=AgentSpec(
            agent_id="supervisor",
            description="Hospital administrator who coordinates the patient outreach workflow by delegating tasks to specialized worker agents"
        ),
        llm_config=llm_config,
        shared_enforcer=enforcer,
        compact_prompt=compact_prompt,
    )

    epidemiologist = AG2FormalAgent(
        spec=AgentSpec(
            agent_id="epidemiologist",
            description="Healthcare expert who defines patient selection criteria. Use SIMPLE condition names for database queries (e.g., 'diabetes', 'prediabetes', 'hypertension', 'obesity') - not clinical codes or detailed descriptions."
        ),
        llm_config=llm_config,
        shared_enforcer=enforcer,
        compact_prompt=compact_prompt,
    )

    data_analyst = AG2FormalAgent(
        spec=AgentSpec(
            agent_id="data_analyst",
            description="Data analyst who retrieves patient information from the hospital database based on specified criteria"
        ),
        llm_config=llm_config,
        shared_enforcer=enforcer,
        compact_prompt=compact_prompt,
    )

    outreach_agent = AG2FormalAgent(
        spec=AgentSpec(
            agent_id="outreach_agent",
            description="Outreach administrator who drafts and sends SMS messages to patients for preventive care outreach"
        ),
        llm_config=llm_config,
        shared_enforcer=enforcer,
        compact_prompt=compact_prompt,
    )

    # Register tools with return schemas
    data_analyst.register_tool(
        "get_patients_by_condition",
        get_patients_by_condition,
        return_schema={
            "patients": [{"id": "str", "first_name": "str", "phone": "str"}],
            "count": "int"
        }
    )

    outreach_agent.register_tool(
        "send_outreach_messages",
        send_outreach_messages,
        return_schema={
            "task_id": "str",
            "sent_count": "int",
            "failed_ids": ["str"]
        }
    )

    # Load and apply config (message schemas)
    config_path = os.path.join(USE_CASE_DIR, "hospitalgpt.yaml")
    if os.path.exists(config_path):
        with open(config_path, "r") as f:
            config = yaml.safe_load(f)

        for agent in [supervisor, epidemiologist, data_analyst, outreach_agent]:
            if agent.agent_id in config.get("agents", {}):
                agent.apply_config(config)

    # Copy tool results directly and preserve the incoming selection task ID.
    # Delivery still traverses schema validation and the recipient policy.
    data_analyst.register_tool_result_message(
        "get_patients_by_condition", "patient_query_result",
        context_fields={"task_id": ("epidemiologist", "selection_criteria")},
    )
    outreach_agent.register_tool_result_message("send_outreach_messages", "outreach_report")

    agents = {
        "supervisor": supervisor,
        "epidemiologist": epidemiologist,
        "data_analyst": data_analyst,
        "outreach_agent": outreach_agent,
    }

    tools = {
        "get_patients_by_condition": get_patients_by_condition,
        "send_outreach_messages": send_outreach_messages,
    }

    return agents, tools


# ============================================================================
# CLI Entry Point
# ============================================================================

if __name__ == "__main__":
    import argparse
    from src.online_enforcer import PolicyEnforcer
    from src.enforcement_config import EnforcementConfig
    from src.formal_groupchat import run_formal_groupchat

    # Parse arguments
    parser = argparse.ArgumentParser(
        description="HospitalGPT - Multi-agent hospital system with MFOTL policy enforcement"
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
        help="Path to enforcement.yaml file with inline MFOTL policies."
    )
    parser.add_argument(
        "--save-chat",
        action="store_true",
        help="Save each agent's chat history to JSON files in logs/chatlogs/"
    )
    add_model_argument(parser)
    args = parser.parse_args()

    # Get LLM config based on --model flag
    try:
        llm_config = get_llm_config(args.model)
    except ValueError as e:
        print(f"ERROR: {e}")
        sys.exit(1)

    print("=" * 70)
    print("HospitalGPT - AG2FormalAgent with Auto-Generated Config")
    print("=" * 70)
    print(f"  Model: {args.model}")
    print()

    # Create shared enforcer
    print("[Step 1] Creating shared enforcer and agents...")
    print()

    shared_enforcer = None

    if args.no_policy:
        shared_enforcer = False
        print("  Policy enforcement: DISABLED (--no-policy)")
    elif args.policy:
        policy_file = args.policy
        if not os.path.exists(policy_file):
            print(f"  ERROR: Policy file not found: {policy_file}")
            sys.exit(1)

        try:
            config = EnforcementConfig(policy_file)
            shared_enforcer = PolicyEnforcer(config)
            print(f"  Policy enforcement: ENABLED")
            print(f"    Config: {policy_file}")
            print(f"    Rules: {len(config.rules)}")
        except Exception as e:
            print(f"  ERROR: Failed to load policy: {e}")
            sys.exit(1)
    else:
        # Auto-detect: policies.yaml in policy/ subdir
        POLICY_DIR = os.path.join(USE_CASE_DIR, "policy")
        policy_file = os.path.join(POLICY_DIR, "policies.yaml")

        if os.path.exists(policy_file):
            try:
                config = EnforcementConfig(policy_file)
                shared_enforcer = PolicyEnforcer(config)
                print(f"  Policy enforcement: ENABLED (auto-detected)")
                print(f"    Config: {policy_file}")
                print(f"    Rules: {len(config.rules)}")
            except Exception as e:
                print(f"  WARNING: Failed to load policy: {e}")
                shared_enforcer = None
        else:
            print("  Policy enforcement: DISABLED (no policies.yaml found)")
            shared_enforcer = None
    print()

    # Create agents using factory function
    agents, tools = create_agents(enforcer=shared_enforcer, llm_config=llm_config)

    print("✓ Supervisor agent created")
    print("✓ Epidemiologist agent created")
    print("✓ Data analyst agent created (with get_patients_by_condition tool)")
    print("✓ Outreach agent created (with send_outreach_messages tool)")
    print()

    # Run workflow
    print("[Step 2] Running formal group chat...")
    print()

    def is_termination_msg(msg: dict) -> bool:
        """Check if the workflow should terminate.

        Terminates after:
        - outreach_report: SMS messages have been sent
        - task_completion: supervisor explicitly ends workflow
        - TERMINATE: explicit termination signal
        """
        content = msg.get("content", "")
        if isinstance(content, str):
            # Stop after outreach report (SMS sent) or task completion
            if any(term in content for term in [
                '"message_type": "outreach_report"',
                '"message_type": "task_completion"',
                "TERMINATE"
            ]):
                return True
        return False

    task = "Conduct patient outreach for diabetes prevention targeting patients aged 45-65"

    print("✓ Starting group chat:")
    print("  - speaker_selection_method: 'auto'")
    print("  - max_rounds: 10")
    print("  - broadcast logging: enabled")
    if shared_enforcer and shared_enforcer is not False:
        print("  - policy enforcement: enabled")
    else:
        print("  - policy enforcement: disabled")
    print()
    print("=" * 70)
    print()

    result, shared_event_buffer, manager = run_formal_groupchat(
        agents=list(agents.values()),
        task=task,
        max_rounds=10,
        llm_config=llm_config,
        enforcer=shared_enforcer if shared_enforcer else None,
        speaker_selection_method="auto",
        is_termination_msg=is_termination_msg,
    )

    # Show combined MFOTL event log
    print()
    print("=" * 70)
    print("Combined MFOTL Event Log (All Agents + Broadcasts)")
    print("=" * 70)
    print()

    all_events = []

    # Add agent events (tool calls)
    for agent in agents.values():
        for timestamp, mfotl_event in agent.monitor.event_buffer:
            all_events.append((timestamp, mfotl_event))

    # Add broadcast events
    for timestamp, mfotl_event in shared_event_buffer:
        all_events.append((timestamp, mfotl_event))

    all_events.sort(key=lambda x: x[0])

    if all_events:
        for timestamp, event in all_events:
            print(f"@{timestamp}")
            print(event)
            print()
    else:
        print("(no events logged)")

    print("=" * 70)
    print("End of MFOTL Log")
    print("=" * 70)
    print()

    # Save log to file
    logs_dir = os.path.join(USE_CASE_DIR, "logs")
    os.makedirs(logs_dir, exist_ok=True)

    from datetime import datetime as dt
    from zoneinfo import ZoneInfo
    cdt = ZoneInfo('America/Chicago')
    timestamp_str = dt.now(cdt).strftime("%Y%m%d_%H%M%S")
    log_filename = f"hospitalgpt_{timestamp_str}.log"
    log_path = os.path.join(logs_dir, log_filename)

    with open(log_path, "w") as f:
        for timestamp, event in all_events:
            f.write(f"@{timestamp} {event};\n")
        if all_events:
            f.write(f"@{all_events[-1][0] + 1}\n")

    latest_path = os.path.join(logs_dir, "latest.log")
    with open(latest_path, "w") as f:
        for timestamp, event in all_events:
            f.write(f"@{timestamp} {event};\n")
        if all_events:
            f.write(f"@{all_events[-1][0] + 1}\n")

    print(f"✓ Log saved to: {log_path}")
    print(f"✓ Latest log: {latest_path}")

    # Save per-agent chat history if requested
    if args.save_chat:
        import json as json_mod

        chatlog_dir = os.path.join(logs_dir, f"chatlogs_{timestamp_str}")
        os.makedirs(chatlog_dir, exist_ok=True)

        for agent_id, agent in agents.items():
            chat_history = []
            for sender, messages in agent.chat_messages.items():
                sender_name = getattr(sender, 'agent_id', None) or getattr(sender, 'name', str(sender))
                for msg in messages:
                    chat_history.append({
                        "from": sender_name,
                        "role": msg.get("role", ""),
                        "content": msg.get("content", ""),
                    })

            chat_file = os.path.join(chatlog_dir, f"{agent_id}.json")
            with open(chat_file, "w") as f:
                json_mod.dump(chat_history, f, indent=2, default=str)

        print()
        print(f"✓ Agent chat histories saved to: {chatlog_dir}/")
        for agent_id in agents:
            print(f"    {agent_id}.json")
