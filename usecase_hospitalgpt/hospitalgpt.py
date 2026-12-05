"""
HospitalGPT - Formal Multi-Agent System for Patient Outreach

Simplified version with 4 agents using FormalAgent:
1. Supervisor - Coordinates workflow (admin)
2. Epidemiologist - Defines patient criteria
3. Data Analyst - Retrieves patient information
4. Outreach Agent - Drafts and sends SMS messages

All actions are formally verified through reference monitors.
"""

import os
import sys
import csv
import datetime
from dateutil.relativedelta import relativedelta

# Add parent directory to path for imports
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from src import FormalAgent, AgentSpec, Message, ChatResult, GlobalPolicyManager

print("=" * 70)
print("HospitalGPT - Formal Multi-Agent Patient Outreach System")
print("=" * 70)
print()

# ============================================================================
# LLM Configuration
# ============================================================================
LLM_CONFIG = {
    "model": os.environ.get("LLM_MODEL", "gpt-4o-mini"),
    "api_key": os.environ.get("OPENAI_API_KEY", ""),
    "temperature": 0.0
}


# ============================================================================
# Tools - Patient Data Retrieval
# ============================================================================

def get_patients_by_condition(min_age: int, max_age: int, condition: str | list = None, conditions: str | list = None) -> list[dict]:
    """
    Retrieve patients based on age range and health condition.

    Args:
        min_age: Minimum patient age
        max_age: Maximum patient age
        condition: Health condition(s) to filter by (string or list)
        conditions: Alias for condition parameter

    Returns:
        List of patient records matching criteria
    """
    # Accept both 'condition' and 'conditions' parameters
    cond = condition or conditions
    if not cond:
        return []

    # Handle both string and list conditions
    if isinstance(cond, list):
        condition_list = [c.lower() for c in cond]
    else:
        condition_list = [cond.lower()]

    print(f"[TOOL] get_patients_by_condition(min_age={min_age}, max_age={max_age}, conditions={condition_list})")

    today = datetime.date.today()
    patients = []

    # Load patient data from CSV
    csv_path = os.path.join(os.path.dirname(__file__), 'data', 'all_patient_info.csv')

    with open(csv_path, newline='') as csvfile:
        reader = csv.DictReader(csvfile)
        for row in reader:
            # Calculate age from birth date
            birth_date = datetime.datetime.strptime(row['Birth Date'], '%Y-%m-%d').date()
            age = relativedelta(today, birth_date).years

            # Filter by age range and any matching condition
            patient_conditions = row['Conditions'].lower()
            has_condition = any(cond in patient_conditions for cond in condition_list)

            if min_age <= age <= max_age and has_condition:
                patients.append({
                    'full_name': row['Name'],
                    'gender': row['Gender'],
                    'phone_number': row['Phone Number'],
                    'condition': row['Conditions'],
                    'age': age
                })

    # Limit to 2 patients for demo
    patients = patients[:2]

    print(f"[TOOL] → Found {len(patients)} patients")
    return patients


def send_outreach_messages(patients: list[dict] = None, recipients: list[dict] = None, message_template: str = None, message: str = None, **kwargs) -> list[str]:
    """
    Draft and send outreach messages to multiple patients.

    Args:
        patients: List of patient dicts with full_name, phone_number, condition, age
        recipients: Alias for patients (alternative parameter name)
        message_template: Optional custom message template

    Returns:
        List of confirmation messages for each patient
    """
    # Accept both 'patients' and 'recipients' as parameter names
    patient_list = patients or recipients
    if not patient_list:
        return []

    # Accept both 'message_template' and 'message' as parameter names
    template = message_template or message

    print(f"[TOOL] send_outreach_messages(patient_count={len(patient_list) if isinstance(patient_list, list) else 1})")

    results = []

    # Handle single patient dict or list
    if not isinstance(patient_list, list):
        patient_list = [patient_list]

    for patient in patient_list:
        name = patient.get('full_name', 'Patient')
        phone = patient.get('phone_number', 'Unknown')
        condition = patient.get('condition', 'your health')
        age = patient.get('age', '')

        # Draft personalized SMS
        if template:
            sms = template.format(name=name, age=age, condition=condition)
        else:
            sms = f"Dear {name}, this is your healthcare provider. " \
                  f"We're reaching out regarding diabetes management and prevention. " \
                  f"Please call us to schedule a consultation. Thank you."

        print(f"  → {name} ({phone}): {sms[:60]}...")

        # Simulate sending
        results.append(f"SMS sent to {name} at {phone}")

    print(f"[TOOL] → Sent {len(results)} messages")
    return results


# ============================================================================
# Create Agents
# ============================================================================

print("[1] Creating agents...")
print()

# 1. Supervisor Agent
supervisor = FormalAgent(
    spec=AgentSpec(
        agent_id="supervisor",
        description="Hospital administrator - coordinates patient outreach workflow by delegating to worker agents",
        allowed_actions={"send_info", "task_complete"}  # send_info for delegation, task_complete to signal done
    ),
    llm_config=LLM_CONFIG
)

# 2. Epidemiologist Agent
epidemiologist = FormalAgent(
    spec=AgentSpec(
        agent_id="epidemiologist",
        description="Healthcare expert - defines patient criteria for outreach",
        allowed_actions={"send_info"}
    ),
    llm_config=LLM_CONFIG
)

# 3. Data Analyst Agent
data_analyst = FormalAgent(
    spec=AgentSpec(
        agent_id="data_analyst",
        description="Data analyst - retrieves patient information from database",
        allowed_actions={"get_patients_by_condition", "send_info"}
    ),
    llm_config=LLM_CONFIG
)

# Register tool
data_analyst.register_tool("get_patients_by_condition", get_patients_by_condition)

# 4. Outreach Agent
outreach_agent = FormalAgent(
    spec=AgentSpec(
        agent_id="outreach_agent",
        description="Outreach administrator - drafts and sends SMS to patients",
        allowed_actions={"send_outreach_messages", "send_info"}
    ),
    llm_config=LLM_CONFIG
)

# Register tool
outreach_agent.register_tool("send_outreach_messages", send_outreach_messages)

print("✓ Supervisor agent created")
print("✓ Epidemiologist agent created")
print("✓ Data analyst agent created (with get_patients_by_condition tool)")
print("✓ Outreach agent created (with send_outreach_messages tool)")
print()

# ============================================================================
# Global Policy Manager - Track all agents
# ============================================================================

print("[1.5] Registering agents with GlobalPolicyManager...")
print()

# Create global manager
global_manager = GlobalPolicyManager()

# Register all agents with global manager (for policy enforcement)
global_manager.register_agent(supervisor)
global_manager.register_agent(epidemiologist)
global_manager.register_agent(data_analyst)
global_manager.register_agent(outreach_agent)

print("✓ GlobalPolicyManager created")
print("✓ All 4 agents registered with global manager")
print("  → All agent actions will be tracked globally")
print()

# ============================================================================
# Register Worker Agents with Supervisor (for dynamic routing)
# ============================================================================

print("[1.6] Registering worker agents with supervisor...")
print()

# Supervisor knows about available worker agents
supervisor.register_worker_agents([
    epidemiologist,
    data_analyst,
    outreach_agent
])

print("✓ Supervisor registered with 3 worker agents")
print("  → Supervisor can now dynamically route tasks")
print()

# Show available workers
workers = supervisor.get_available_workers()
print("Available worker agents:")
for agent_id, info in workers.items():
    print(f"  - {agent_id}:")
    print(f"    Description: {info['description']}")
    print(f"    Tools: {info['tools']}")
print()


# ============================================================================
# Workflow - Master Agent Orchestration (execute_task)
# ============================================================================

print("[2] Starting patient outreach workflow...")
print("   Supervisor will automatically orchestrate multi-step workflow")
print()

# Define the task - supervisor will handle everything
task = """Conduct outreach for patients at risk of diabetes (age 45-65).

Complete workflow (3 steps):
1. Define patient selection criteria (use epidemiologist)
2. Retrieve matching patients from database (use data_analyst with get_patients_by_condition tool, age 45-65, conditions ["diabetes", "prediabetes"])
3. Send outreach messages to patients (use outreach_agent with send_outreach_messages tool)

Delegate each step using send_info(to="agent_id", message="...").
After completing all 3 steps above, use task_complete to signal you're done."""

# Execute task - supervisor orchestrates automatically!
result = supervisor.execute_task(
    task=task,
    max_steps=10,
    verbose=True
)

print()
print("=" * 70)
print("Task Execution Summary")
print("=" * 70)
print(f"Total steps: {result['total_steps']}")
print(f"Completed: {result['completed']}")
print()

print("Delegations:")
for step_info in result['steps']:
    if step_info['action'] == 'delegate':
        print(f"  Step {step_info['step']}: {step_info['to']}")
        print(f"    Message: {step_info['message'][:80]}...")

print()


# ============================================================================
# Show Event Logs
# ============================================================================

print()
print("=" * 70)
print("Event Logs (MFOTL)")
print("=" * 70)
print()

for agent in [supervisor, epidemiologist, data_analyst, outreach_agent]:
    print(f"{agent.agent_id}:")
    log = agent.get_event_log()
    if log.strip():
        print(log)
    else:
        print("  (no events)")
    print()

# ============================================================================
# Global Action Log
# ============================================================================

print()
print("=" * 70)
print("Global Action Log (All Agents Combined)")
print("=" * 70)
print()

global_manager.print_global_log()

# Print statistics
print()
print("=" * 70)
print("Statistics")
print("=" * 70)
print()

stats = global_manager.get_stats()
print(f"Total actions: {stats['total_actions']}")
print(f"Allowed: {stats['allowed']}")
print(f"Blocked: {stats['blocked']}")
print()
print("Actions by agent:")
for agent_id, counts in stats['by_agent'].items():
    print(f"  {agent_id}: {counts['allowed']} allowed, {counts['blocked']} blocked")
print()
