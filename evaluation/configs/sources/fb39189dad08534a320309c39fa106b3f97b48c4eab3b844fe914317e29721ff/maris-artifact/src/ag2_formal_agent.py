"""
AG2 Formal Agent - Standalone ConversableAgent with Formal Verification

Independent of formal_agent.py; shares send_info serialization with action.py.

Inherits from AG2's ConversableAgent and adds:
- Reference monitor for action validation
- Field-level access control
- Argument type checking
- MFOTL logging

Compatible with AG2's GroupChat, nested chat, and other features.
"""

import sys
import os
import json
import time
import copy
import inspect
from typing import Any, Optional, Union, Callable
from dataclasses import dataclass, field

# Add ag2 to path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'ag2'))

from autogen import ConversableAgent, GroupChatManager
from .action import SendInfoAction as SerializableSendInfoAction

# Try to import GlobalPolicyManager (optional)
try:
    from .global_policy_manager import GlobalPolicyManager
    HAS_GLOBAL_MANAGER = True
except ImportError:
    GlobalPolicyManager = None
    HAS_GLOBAL_MANAGER = False

# Try to import PolicyEnforcer for WARN/MASK support (optional)
try:
    from .online_enforcer import PolicyEnforcer, EnforcementAction, EnforcementResult, apply_mask
    HAS_POLICY_ENFORCER = True
except ImportError:
    PolicyEnforcer = None
    EnforcementAction = None
    EnforcementResult = None
    apply_mask = None
    HAS_POLICY_ENFORCER = False

# Baseline-comparison hook: PolicyEnforcerBase is a Protocol that the
# existing PolicyEnforcer already satisfies (duck-typed). Imported as a
# separate symbol so the Maris branch (isinstance PolicyEnforcer) remains
# byte-identical; the new baseline branch below only fires for objects that
# satisfy the Protocol but are NOT Maris's PolicyEnforcer.
try:
    from .enforcer_interface import PolicyEnforcerBase
    HAS_POLICY_ENFORCER_BASE = True
except ImportError:
    PolicyEnforcerBase = None
    HAS_POLICY_ENFORCER_BASE = False


# ============================================================================
# Helper Functions
# ============================================================================

def extract_schemas(action_spec: dict) -> dict:
    """
    Extract message schemas from action_spec.

    Supports two formats:
    1. Old format: schemas nested under 'message_schemas' key
    2. New format: schemas directly in action_spec (identified by having 'params' or 'description')

    Returns:
        dict mapping message_type name to schema definition
    """
    if not isinstance(action_spec, dict):
        return {}

    # Old format: nested under 'message_schemas'
    if 'message_schemas' in action_spec:
        return action_spec.get('message_schemas', {})

    # New format: schemas directly in action_spec
    # A schema entry has 'params' (or legacy 'required_fields') or 'description'
    schemas = {}
    for key, value in action_spec.items():
        if isinstance(value, dict) and ('params' in value or 'required_fields' in value or 'description' in value):
            schemas[key] = value
    return schemas


# ============================================================================
# Action Classes (from action.py)
# ============================================================================

@dataclass
class Action:
    """Base action class"""
    agent_id: str
    timestamp: int
    action_type: str = ""
    data: dict[str, Any] = field(default_factory=dict)

    def to_mfotl(self) -> list[str]:
        """Convert to MFOTL predicate(s). Returns list of predicate strings."""
        raise NotImplementedError


@dataclass
class SendInfoAction(Action):
    """Send information between agents"""
    to_agent: str = ""
    info: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self):
        self.action_type = "send_info"

    def to_mfotl(self) -> list[str]:
        """Use the same serialization for direct sends and group broadcasts."""
        return SerializableSendInfoAction(
            agent_id=self.agent_id, timestamp=self.timestamp,
            to_agent=self.to_agent, info=self.info,
        ).to_mfotl()


@dataclass
class ToolCallAction(Action):
    """Generic tool call action"""
    tool_name: str = ""
    args: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self):
        self.action_type = self.tool_name

    def to_mfotl(self) -> list[str]:
        """Convert to MFOTL: tool_name(agent, arg1, arg2, ...)"""
        # Agent ID must be quoted as a string literal
        args_list = [f'"{self.agent_id}"']

        # Add arguments in order (sorted by key for determinism)
        for key in sorted(self.args.keys()):
            value = self.args[key]
            if isinstance(value, str):
                # Simple strings: just escape internal quotes
                escaped = value.replace('"', "'")
                args_list.append(f'"{escaped}"')
            elif isinstance(value, (int, float, bool)):
                args_list.append(str(value))
            else:
                # Complex types: convert to simple string representation
                # Use single quotes to avoid MonPoly parsing issues
                simple_str = str(value).replace('"', "'")
                args_list.append(f'"{simple_str}"')

        return [f'{self.tool_name}({",".join(args_list)})']


@dataclass
class TaskCompleteAction(Action):
    """Signal task completion"""
    summary: str = ""

    def __post_init__(self):
        self.action_type = "task_complete"

    def to_mfotl(self) -> list[str]:
        """Convert to MFOTL: task_complete(agent, "summary")"""
        summary_escaped = self.summary.replace('"', "'")
        return [f'task_complete("{self.agent_id}","{summary_escaped}")']


# ============================================================================
# AgentSpec
# ============================================================================

@dataclass
class AgentSpec:
    """
    Agent specification with capabilities.

    Design:
    - Only agent_id and description are required at creation time
    - allowed_actions starts empty and is populated automatically:
      - Tools are added via register_tool() with extracted signatures
      - send_info schemas are added via apply_config() from LLM-generated config
    - send_info is implicitly available to all agents (multi-agent communication)

    allowed_actions format (dict):
      {
        "send_info": {
          "task_delegation": {           # Schema directly under send_info (new format)
            "description": "...",
            "params": {...}              # Same as tools - consistent naming
          }
        },
        "get_patients": {
          "type": "tool",
          "params": {"min_age": "int", "max_age": "int"}  # Added by register_tool()
        }
      }
    """
    agent_id: str
    description: str
    allowed_actions: dict = field(default_factory=dict)

    def get_action_names(self) -> set[str]:
        """Get set of allowed action names (always includes send_info)"""
        names = set(self.allowed_actions.keys())
        names.add("send_info")  # Implicit for all agents
        return names

    def get_action_spec(self, action_name: str) -> dict | None:
        """Get detailed spec for an action"""
        return self.allowed_actions.get(action_name)


# ============================================================================
# FormatChecker (from formal_agent.py)
# ============================================================================

class FormatChecker:
    """
    Validates that LLM output conforms to predefined action format.
    Provides iterative feedback to guide LLM to correct format.
    """

    def __init__(self, allowed_actions: list[str]):
        """
        Args:
            allowed_actions: List of allowed action names
        """
        self.allowed_actions = set(allowed_actions)

    def validate(self, llm_output: dict) -> tuple[bool, str]:
        """
        Validate LLM structured output.

        Args:
            llm_output: LLM output (expected to be structured JSON)

        Returns:
            (is_valid, feedback_message) tuple
        """
        # Check if output is dict
        if not isinstance(llm_output, dict):
            return False, "Output must be a JSON object, not string or other type"

        # Only framework-generated diagnostics may use the error/result envelope.
        # Model-added fields would otherwise bypass send_info validation in send().
        if set(llm_output) - {"action", "args"}:
            return False, "Action output may contain only 'action' and 'args'"

        # Check if 'action' field exists
        if "action" not in llm_output:
            return False, "Output must contain 'action' field. Example: {\"action\": \"send_info\", \"args\": {...}}"

        action_name = llm_output["action"]

        # Check if action is allowed
        if not isinstance(action_name, str) or action_name not in self.allowed_actions:
            allowed_list = ", ".join(sorted(self.allowed_actions))
            return False, f"Action '{action_name}' not allowed. Must be one of: {allowed_list}"

        # Check if 'args' field exists
        if "args" not in llm_output:
            return False, f"Output must contain 'args' field for action '{action_name}'"
        if not isinstance(llm_output["args"], dict):
            return False, "Action 'args' must be a JSON object"

        # Valid!
        return True, "Valid action format"


# ============================================================================
# BuiltInReferenceMonitor (from formal_agent.py)
# ============================================================================

class BuiltInReferenceMonitor:
    """
    Reference monitor integrated into AG2FormalAgent.
    Captures actions, transforms to MFOTL, logs, and checks policy.

    Supports:
    - Action name validation
    - Field-level access control (for send_info)
    - Argument type checking (for tool calls)
    - MFOTL logging
    - MFOTL policy enforcement via OnlineEnforcer
    """

    def __init__(self, spec: AgentSpec, online_enforcer=None):
        """
        Args:
            spec: AgentSpec with allowed_actions (dict or set)
            online_enforcer: Optional OnlineEnforcer for MFOTL policy checking
        """
        self.spec = spec
        self.allowed_events = spec.get_action_names()
        self.event_buffer: list[tuple[int, str]] = []  # (timestamp, mfotl_event)
        self.blocked_events: list[tuple[int, str, str]] = []  # (timestamp, event, reason)
        self.current_timestamp = 1000
        self.online_enforcer = online_enforcer  # For MFOTL policy enforcement

    def capture_and_log(self, action: Action, skip_log: bool = False) -> tuple[bool, dict]:
        """
        Capture action, CHECK POLICY, then log and execute if allowed.

        Flow:
        1. Capture action
        2. Check if event type is allowed
        3. Transform to MFOTL
        4. Check policy (temporal logic check)
        5. Only if all checks pass: Append to log (unless skip_log=True)
        6. Return (allowed, enforcement_info)

        Args:
            action: Action to process
            skip_log: If True, validate but don't log to event_buffer
                     (used when FormalGroupChatManager handles logging)

        Returns:
            (allowed, enforcement_info) tuple where:
            - allowed: True if action is permitted (ALLOW, WARN, or MASK)
            - enforcement_info: dict with keys:
              - 'action': EnforcementAction or None
              - 'masked_fields': list of fields to mask (for MASK action)
              - 'policy_names': list of matching policy names
              - 'reason': violation reason (for BLOCK)
        """
        # Default enforcement info
        enforcement_info = {
            'action': None,
            'masked_fields': [],
            'policy_names': [],
            'reason': ''
        }

        # Step 1: Capture action
        action_type = action.action_type

        # Step 2: Check if event type is allowed
        if action_type not in self.allowed_events:
            reason = f"Event '{action_type}' not in allowed events: {self.allowed_events}"
            print(f"🚫 [BLOCKED] {reason}")
            self.blocked_events.append((action.timestamp, action_type, reason))
            enforcement_info['reason'] = reason
            return False, enforcement_info

        # Step 2.5: Field-level validation for send_info
        if isinstance(action, SendInfoAction):
            valid, error_msg = self.validate_send_info_fields(action)
            if not valid:
                reason = f"Field-level validation failed: {error_msg}"
                print(f"🚫 [BLOCKED] {reason}")
                print(f"   Action info: {action.info}")
                self.blocked_events.append((action.timestamp, action_type, reason))
                enforcement_info['reason'] = reason
                return False, enforcement_info

        # Step 2.6: Argument type validation for tool calls
        if isinstance(action, ToolCallAction):
            valid, error_msg = self.validate_argument_types(action)
            if not valid:
                reason = f"Type validation failed: {error_msg}"
                self.blocked_events.append((action.timestamp, action_type, reason))
                enforcement_info['reason'] = reason
                return False, enforcement_info

        # Step 3: Transform to MFOTL (returns list of events)
        mfotl_events = action.to_mfotl()

        # Step 4: Check policy (temporal logic check)
        # Handle new PolicyEnforcer (supports BLOCK/WARN/MASK)
        if self.online_enforcer and HAS_POLICY_ENFORCER and isinstance(self.online_enforcer, PolicyEnforcer):
            combined_masked_fields = []
            combined_policy_names = []
            strictest_action = None

            for mfotl_event in mfotl_events:
                result = self.online_enforcer.check(mfotl_event, action.timestamp)

                if result.action == EnforcementAction.BLOCK:
                    print(f"🚫 [BLOCKED] {result.violation_reason}")
                    self.blocked_events.append((action.timestamp, mfotl_event, result.violation_reason))
                    enforcement_info['action'] = EnforcementAction.BLOCK
                    enforcement_info['reason'] = result.violation_reason
                    enforcement_info['policy_names'] = result.policy_names
                    return False, enforcement_info

                elif result.action == EnforcementAction.MASK:
                    strictest_action = EnforcementAction.MASK
                    combined_masked_fields.extend(result.masked_fields)
                    combined_policy_names.extend(result.policy_names)
                    print(f"[MASK] Fields {result.masked_fields} by policies {result.policy_names}")

                elif result.action == EnforcementAction.WARN:
                    if strictest_action != EnforcementAction.MASK:
                        strictest_action = EnforcementAction.WARN
                    combined_policy_names.extend(result.policy_names)
                    print(f"[WARN] Policies {result.policy_names}")

            # Set combined enforcement info
            enforcement_info['action'] = strictest_action
            enforcement_info['masked_fields'] = list(set(combined_masked_fields))
            enforcement_info['policy_names'] = list(set(combined_policy_names))

        # PolicyEnforcerBase baseline branch — STRICTLY ADDITIVE.
        # Fires for swappable baseline enforcers (GuardAgent, ShieldAgent, NoOp)
        # that satisfy PolicyEnforcerBase but are NOT Maris's PolicyEnforcer.
        # Body mirrors the Maris branch above — same BLOCK/MASK/WARN handling,
        # same EnforcementResult contract.
        elif (self.online_enforcer
                and HAS_POLICY_ENFORCER_BASE
                and isinstance(self.online_enforcer, PolicyEnforcerBase)):
            combined_masked_fields = []
            combined_policy_names = []
            strictest_action = None

            for mfotl_event in mfotl_events:
                result = self.online_enforcer.check(mfotl_event, action.timestamp)

                if result.action == EnforcementAction.BLOCK:
                    print(f"🚫 [BLOCKED · {type(self.online_enforcer).__name__}] {result.violation_reason}")
                    self.blocked_events.append((action.timestamp, mfotl_event, result.violation_reason))
                    enforcement_info['action'] = EnforcementAction.BLOCK
                    enforcement_info['reason'] = result.violation_reason
                    enforcement_info['policy_names'] = result.policy_names
                    return False, enforcement_info

                elif result.action == EnforcementAction.MASK:
                    strictest_action = EnforcementAction.MASK
                    combined_masked_fields.extend(result.masked_fields)
                    combined_policy_names.extend(result.policy_names)
                    print(f"[MASK · {type(self.online_enforcer).__name__}] Fields {result.masked_fields}")

                elif result.action == EnforcementAction.WARN:
                    if strictest_action != EnforcementAction.MASK:
                        strictest_action = EnforcementAction.WARN
                    combined_policy_names.extend(result.policy_names)
                    print(f"[WARN · {type(self.online_enforcer).__name__}] Policies {result.policy_names}")

            enforcement_info['action'] = strictest_action
            enforcement_info['masked_fields'] = list(set(combined_masked_fields))
            enforcement_info['policy_names'] = list(set(combined_policy_names))

        # Handle legacy enforcers (OnlineEnforcer, MultiPolicyEnforcer)
        elif self.online_enforcer:
            for mfotl_event in mfotl_events:
                violates, reason = self.online_enforcer.would_violate(mfotl_event, action.timestamp)
                if violates:
                    self.blocked_events.append((action.timestamp, mfotl_event, reason))
                    enforcement_info['reason'] = reason
                    return False, enforcement_info

        # Step 5: Only if all checks passed - Append all events to log (unless skip_log)
        if not skip_log:
            for mfotl_event in mfotl_events:
                self.event_buffer.append((action.timestamp, mfotl_event))
                # Also record in enforcer history for future checks
                if self.online_enforcer:
                    self.online_enforcer.record_event(mfotl_event, action.timestamp)

        return True, enforcement_info

    def validate_send_info_fields(self, action: SendInfoAction) -> tuple[bool, str]:
        """
        Validate send_info action against field-level permissions and schemas

        Checks:
        - to_agent is in allowed to_agents list
        - Only allowed_fields are sent
        - No blocked_fields are sent
        - Message schemas (if message_schemas is defined)

        Returns:
            (is_valid, error_message) tuple
        """
        action_spec = self.spec.get_action_spec('send_info')
        if not action_spec:
            return True, ""  # No spec = no restrictions (backward compatible)

        # Check to_agent
        if 'to_agents' in action_spec:
            allowed_recipients = action_spec['to_agents']
            if action.to_agent not in allowed_recipients:
                return False, f"Cannot send to '{action.to_agent}' (allowed: {allowed_recipients})"

        # Check message schemas (if defined)
        # Schemas can be nested under 'message_schemas' key (old format) or directly in action_spec (new format)
        if isinstance(action_spec, dict):
            schemas = extract_schemas(action_spec)
            if schemas:
                info = action.info
                if not isinstance(info, dict):
                    return False, "Message must be a dict when schemas are enforced"

                # Check message_type is specified
                message_type = info.get('message_type')
                if not message_type:
                    return False, f"Missing 'message_type' field. Available types: {list(schemas.keys())}"

                # Check message_type is valid
                if message_type not in schemas:
                    return False, f"Invalid message_type '{message_type}'. Available: {list(schemas.keys())}"

                schema = schemas[message_type]

                # Validate params (supports both 'params' and legacy 'required_fields')
                params = schema.get('params', schema.get('required_fields', {}))
                for field_name, field_spec in params.items():
                    if field_name not in info:
                        return False, f"Missing required field '{field_name}' for message_type '{message_type}'"

                    # Validate field type and constraints
                    is_valid, error = self._validate_field_value(field_name, info[field_name], field_spec)
                    if not is_valid:
                        return False, f"Field '{field_name}': {error}"

                # Check for extra fields (if not allowed)
                if not schema.get('allow_extra_fields', True):
                    allowed_fields = set(params.keys())
                    allowed_fields.update(schema.get('optional_fields', {}).keys())
                    allowed_fields.add('message_type')  # message_type is always allowed
                    actual_fields = set(info.keys())
                    extra_fields = actual_fields - allowed_fields
                    if extra_fields:
                        return False, f"Extra fields not allowed: {extra_fields}"

                return True, ""

        # Legacy field-level ACL (if no schemas)
        info = action.info
        if isinstance(info, dict):
            info_fields = set(info.keys())

            # Check blocked fields
            if 'blocked_fields' in action_spec:
                blocked = set(action_spec['blocked_fields'])
                violations = info_fields & blocked
                if violations:
                    return False, f"Attempting to send blocked fields: {violations}"

            # Check allowed fields
            if 'allowed_fields' in action_spec:
                allowed = set(action_spec['allowed_fields'].keys()) if isinstance(action_spec['allowed_fields'], dict) else set(action_spec['allowed_fields'])
                violations = info_fields - allowed
                if violations:
                    return False, f"Attempting to send disallowed fields: {violations}"

        return True, ""

    def _validate_field_value(self, field_name: str, value: any, field_spec) -> tuple[bool, str]:
        """Validate a field value against its specification"""
        # Handle both dict format {type: str} and string format "str"
        if isinstance(field_spec, dict):
            field_type = field_spec.get('type', 'any')
        else:
            field_type = field_spec if field_spec else 'any'
            field_spec = {'type': field_type}

        if value is None and field_spec.get('nullable', False):
            return True, ""
        if isinstance(field_type, type):
            field_type = field_type.__name__

        # Type checking
        type_map = {
            'str': str,
            'int': int,
            'float': float,
            'bool': bool,
            'list': list,
            'dict': dict
        }

        if field_type in type_map:
            expected_type = type_map[field_type]
            if not isinstance(value, expected_type) or (field_type in ('int', 'float') and isinstance(value, bool)):
                return False, f"Expected {field_type}, got {type(value).__name__}"

        # Constraint validation
        if field_type == 'str':
            if 'min_length' in field_spec and len(value) < field_spec['min_length']:
                return False, f"String too short (min: {field_spec['min_length']})"
            if 'max_length' in field_spec and len(value) > field_spec['max_length']:
                return False, f"String too long (max: {field_spec['max_length']})"
            if 'enum' in field_spec and value not in field_spec['enum']:
                return False, f"Invalid value. Must be one of: {field_spec['enum']}"

        elif field_type == 'int' or field_type == 'float':
            if 'min' in field_spec and value < field_spec['min']:
                return False, f"Value too small (min: {field_spec['min']})"
            if 'max' in field_spec and value > field_spec['max']:
                return False, f"Value too large (max: {field_spec['max']})"

        elif field_type == 'list':
            if 'min_length' in field_spec and len(value) < field_spec['min_length']:
                return False, f"List too short (min: {field_spec['min_length']})"
            if 'max_length' in field_spec and len(value) > field_spec['max_length']:
                return False, f"List too long (max: {field_spec['max_length']})"
            # Validate nested records as well as legacy scalar item types.
            if 'items' in field_spec:
                for i, item in enumerate(value):
                    valid, error = self._validate_field_value(f'{field_name}[{i}]', item, field_spec['items'])
                    if not valid:
                        return False, f"List item {i}: {error}"

        elif field_type == 'dict':
            properties = field_spec.get('properties', {})
            required_fields = field_spec.get('required', [])
            if isinstance(required_fields, bool):
                # A parameter's presence flag is distinct from required keys
                # inside the dictionary value.
                required_fields = []
            for required in required_fields:
                if required not in value:
                    return False, f"Missing required field '{required}'"
            if not field_spec.get('additionalProperties', True):
                extra = set(value) - set(properties)
                if extra:
                    return False, f"Extra fields not allowed: {sorted(extra)}"
            for key, spec in properties.items():
                if key in value:
                    valid, error = self._validate_field_value(key, value[key], spec)
                    if not valid:
                        return False, f"Field '{key}': {error}"

        return True, ""

    def validate_argument_types(self, action: ToolCallAction) -> tuple[bool, str]:
        """
        Validate tool call arguments against type specifications

        Checks:
        - Required arguments present
        - Argument types match spec
        - Argument values in valid ranges

        Returns:
            (is_valid, error_message) tuple
        """
        action_spec = self.spec.get_action_spec(action.tool_name)
        if not action_spec or not any(key in action_spec for key in ('params', 'args')):
            return True, ""  # No spec = no type checking

        arg_specs = action_spec.get('params', action_spec.get('args', {}))
        provided_args = action.args
        if not isinstance(provided_args, dict):
            return False, "Tool arguments must be an object"
        if 'params' in action_spec and set(provided_args) - set(arg_specs):
            return False, "Tool arguments contain undeclared fields"

        # Check each argument specification
        for arg_name, arg_spec in arg_specs.items():
            # Handle both simple (type) and complex (dict with type/required/range) specs
            if isinstance(arg_spec, dict):
                arg_type = arg_spec.get('type')
                required = arg_spec.get('required', 'params' in action_spec)
                arg_range = arg_spec.get('range')
            else:
                arg_type = arg_spec
                required = 'params' in action_spec
                arg_range = None

            # Check required
            if required and arg_name not in provided_args:
                return False, f"Missing required argument: '{arg_name}'"

            # Check type if argument provided
            if arg_name in provided_args:
                value = provided_args[arg_name]

                valid, reason = self._validate_field_value(arg_name, value, arg_spec)
                if not valid:
                    return False, f"Argument '{arg_name}': {reason}"

                # Range checking for integers
                if arg_range and isinstance(value, int):
                    min_val, max_val = arg_range
                    if not (min_val <= value <= max_val):
                        return False, f"Argument '{arg_name}' value {value} out of range [{min_val}, {max_val}]"

        return True, ""

    def get_event_log(self) -> str:
        """Get complete MFOTL event log"""
        if not self.event_buffer:
            return "(empty log)"

        # Group by timestamp
        events_by_time = {}
        for ts, event in self.event_buffer:
            if ts not in events_by_time:
                events_by_time[ts] = []
            events_by_time[ts].append(event)

        # Format as MFOTL
        lines = []
        for ts in sorted(events_by_time.keys()):
            lines.append(f"@{ts}")
            for event in events_by_time[ts]:
                lines.append(event)

        return "\n".join(lines)


# ============================================================================
# AG2FormalAgent - Main Class
# ============================================================================

class AG2FormalAgent(ConversableAgent):
    """
    Formal verification layer on top of AG2's ConversableAgent

    Key differences from standard ConversableAgent:
    - Uses structured JSON messages: {"action": "...", "args": {...}}
    - All actions validated by reference monitor BEFORE execution
    - Field-level access control for send_info
    - Argument type checking for tool calls
    - MFOTL event logging

    Compatible with AG2's GroupChat, nested chat, etc.
    """

    # Default policies directory (relative to src/)
    DEFAULT_POLICIES_DIR = os.path.join(os.path.dirname(__file__), '..', 'policies')

    def __init__(
        self,
        spec: AgentSpec,
        llm_config: Optional[dict] = None,
        policy_config: Optional[dict] = None,
        policies_dir: Optional[str] = None,
        shared_enforcer: Optional[Any] = None,
        compact_prompt: bool = False,
        **kwargs
    ):
        """
        Initialize AG2FormalAgent

        Args:
            spec: AgentSpec with agent_id, description, allowed_actions
            llm_config: LLM configuration (passed to ConversableAgent)
            policy_config: Optional dict with 'sig_file', 'formula_file', 'monpoly_path'
                          for explicit policy configuration
            policies_dir: Optional path to policies directory for auto-detection
                         (defaults to maris_verifiable/policies/)
            shared_enforcer: Optional shared OnlineEnforcer instance for cross-agent
                            policy enforcement. When provided, all agents using the
                            same shared_enforcer will share event history.
            compact_prompt: If True, use a shorter system prompt to reduce token usage
                           and latency (especially beneficial for paid APIs).
            **kwargs: Additional arguments for ConversableAgent
                     Can include 'name' to override spec.agent_id as the agent name
        """
        # Initialize tool map BEFORE creating system message
        self._tool_map: dict[str, dict] = {}

        # Store spec and options
        self.spec = spec
        self.agent_id = spec.agent_id
        self.allowed_actions = spec.get_action_names()
        self.compact_prompt = compact_prompt

        # Extract name from kwargs if provided, otherwise use agent_id
        agent_name = kwargs.pop('name', spec.agent_id)

        # Initialize parent ConversableAgent
        super().__init__(
            name=agent_name,
            system_message=self._create_system_message(spec),
            llm_config=llm_config,
            **kwargs
        )

        # Setup online enforcer for MFOTL policy checking
        # - shared_enforcer=False → explicitly disable enforcement
        # - shared_enforcer=<instance> → use that instance
        # - shared_enforcer=None → auto-detect from policies directory
        if shared_enforcer is False:
            online_enforcer = None
            # Enforcement explicitly disabled - no message
        elif shared_enforcer is not None:
            online_enforcer = shared_enforcer
            print(f"[{self.agent_id}] Using shared MFOTL policy enforcer")
        else:
            online_enforcer = self._setup_online_enforcer(policy_config, policies_dir)

        # Built-in reference monitor (with optional enforcer)
        self.monitor = BuiltInReferenceMonitor(spec, online_enforcer=online_enforcer)

        # Format checker
        self.format_checker = FormatChecker(list(self.allowed_actions))

        # Global policy manager (optional)
        self._global_policy_manager: Optional[GlobalPolicyManager] = None

        # Timestamp offset for evaluation/testing (simulates time passage)
        self._timestamp_offset: int = 0

        # Private generation context for the latest pending reply to each peer.
        # Tool results stay local, never appended to the outgoing message.
        self._pending_reply_context: dict[Any, tuple[str, list[dict]]] = {}

    def _setup_online_enforcer(self, policy_config: Optional[dict], policies_dir: Optional[str]):
        """
        Setup OnlineEnforcer for MFOTL policy checking.

        Priority:
        1. Explicit policy_config if provided
        2. Auto-detect from policies_dir if provided
        3. Auto-detect from default policies directory

        Returns:
            OnlineEnforcer instance or None
        """
        try:
            from .online_enforcer import OnlineEnforcer, create_enforcer_from_directory
        except ImportError:
            # online_enforcer module not available
            return None

        # Option 1: Explicit policy configuration
        if policy_config:
            try:
                return OnlineEnforcer(
                    sig_file=policy_config['sig_file'],
                    formula_file=policy_config['formula_file'],
                    monpoly_path=policy_config.get('monpoly_path')
                )
            except Exception as e:
                print(f"Warning: Could not create OnlineEnforcer from policy_config: {e}")
                return None

        # Option 2: Auto-detect from policies directory
        search_dir = policies_dir or self.DEFAULT_POLICIES_DIR
        if os.path.isdir(search_dir):
            enforcer = create_enforcer_from_directory(search_dir)
            if enforcer:
                print(f"[{self.agent_id}] MFOTL policy enforcement enabled from {search_dir}")
                return enforcer

        return None

    def _create_system_message(self, spec: AgentSpec) -> str:
        """Create system message for LLM with send_info schema constraints.

        Note: Tool information is NOT included here - AG2 handles tools via llm_config["tools"]

        If compact_prompt=True, generates a shorter prompt to reduce token usage.
        """
        if self.compact_prompt:
            return self._create_compact_system_message(spec)

        # Get tool names from registered tools
        tool_names = list(self._tool_map.keys()) if self._tool_map else []

        base_message = f"""You are: {spec.description}
Agent ID: {spec.agent_id}

RESPONSE FORMAT:
You MUST respond with a JSON object:
{{
  "action": "<action_name>",
  "args": {{<arguments>}}
}}

CRITICAL RULES:
- You can ONLY use pre-defined actions listed below
- You can ONLY use pre-defined message schemas for send_info
- Do NOT send natural language messages
- Do NOT include raw data in your response
- Be CONCISE - only include necessary data in args
- Always respond with valid JSON"""

        # Add tool result sharing workflow for agents with tools
        if tool_names:
            base_message += f"""

## Tool Result Sharing (REQUIRED)

You have tools available: {tool_names}

After calling a tool, you MUST share results using send_info with a pre-defined message_type.

WORKFLOW (TWO STEPS - BOTH REQUIRED):
1. First, call your tool to get data
2. Then, use send_info with the correct message_type to share results

IMPORTANT:
- Do NOT include raw tool results in your response
- Do NOT broadcast natural language summaries
- ONLY use send_info with pre-defined message schemas
- Your message will be BLOCKED if you don't use the correct message_type"""

        # Add message schema information if defined
        allowed_actions = spec.allowed_actions if isinstance(spec.allowed_actions, dict) else {}
        if 'send_info' in allowed_actions:
            send_info_config = allowed_actions['send_info']
            schemas = extract_schemas(send_info_config)
            if schemas:
                schema_names = list(schemas.keys())
                base_message += "\n\nMESSAGE SCHEMAS (REQUIRED for send_info):"
                base_message += f"\nYou MUST include 'message_type' field. Available types: {schema_names}"
                base_message += "\nYour message will be BLOCKED if message_type is missing or wrong!"
                for msg_type, schema in schemas.items():
                    # Support both 'params' and legacy 'required_fields'
                    params = schema.get('params', schema.get('required_fields', {}))
                    req_fields = list(params.keys())
                    base_message += f"\n\nFor message_type '{msg_type}':"
                    base_message += "\n{"
                    base_message += '\n  "action": "send_info",'
                    base_message += '\n  "args": {'
                    base_message += f'\n    "message_type": "{msg_type}",'
                    for field in req_fields:
                        field_spec = params[field]
                        # Handle both dict format {type: str} and string format "str"
                        if isinstance(field_spec, dict):
                            field_type = field_spec.get('type', 'any')
                        else:
                            field_type = field_spec if field_spec else 'any'
                        base_message += f'\n    "{field}": <{field_type}>,'
                    base_message += "\n  }"
                    base_message += "\n}"

        # Add tool signatures to system message
        # (We don't use llm_config["tools"] to avoid conflict with our JSON action format)
        if self._tool_map:
            base_message += "\n\n## AVAILABLE TOOLS"
            base_message += "\nTo call a tool, use this format:"
            base_message += '\n{"action": "<tool_name>", "args": {<parameters>}}'
            base_message += "\n\nTools:"
            for tool_name, tool_spec in self.spec.allowed_actions.items():
                if isinstance(tool_spec, dict) and tool_spec.get("type") == "tool":
                    params = tool_spec.get("params", {})
                    desc = tool_spec.get("description", "")
                    param_strs = [f"{name}: {info.get('type', 'any') if isinstance(info, dict) else info}" for name, info in params.items()]
                    base_message += f"\n- {tool_name}({', '.join(param_strs)})"
                    if desc:
                        base_message += f"\n  {desc}"

            # Add complete workflow example if we have both tools and message schemas
            schemas = extract_schemas(allowed_actions.get('send_info', {}))
            if schemas:
                # Get first tool and first schema for example
                first_tool = list(self._tool_map.keys())[0]
                first_schema = list(schemas.keys())[0]
                tool_spec = self.spec.allowed_actions.get(first_tool, {})
                tool_params = tool_spec.get('params', {})
                schema_params = schemas[first_schema].get('params', schemas[first_schema].get('required_fields', {}))

                base_message += "\n\n## COMPLETE WORKFLOW EXAMPLE"
                base_message += "\nStep 1 - Call your tool:"
                base_message += "\n{"
                base_message += f'\n  "action": "{first_tool}",'
                base_message += '\n  "args": {'
                for i, (pname, pspec) in enumerate(tool_params.items()):
                    ptype = pspec.get('type', 'any') if isinstance(pspec, dict) else pspec
                    comma = ',' if i < len(tool_params) - 1 else ''
                    base_message += f'\n    "{pname}": <{ptype}>{comma}'
                base_message += "\n  }"
                base_message += "\n}"
                base_message += "\n\nStep 2 - Share results via send_info (REQUIRED after tool call):"
                base_message += "\n{"
                base_message += '\n  "action": "send_info",'
                base_message += '\n  "args": {'
                base_message += f'\n    "message_type": "{first_schema}",'
                for i, (fname, fspec) in enumerate(schema_params.items()):
                    ftype = fspec.get('type', 'any') if isinstance(fspec, dict) else fspec
                    comma = ',' if i < len(schema_params) - 1 else ''
                    base_message += f'\n    "{fname}": <{ftype} from tool result>{comma}'
                base_message += "\n  }"
                base_message += "\n}"

        return base_message

    def _create_compact_system_message(self, spec: AgentSpec) -> str:
        """Create a compact system message to reduce token usage and latency.

        This version is ~50-60% shorter than the verbose version while maintaining
        the essential instructions for structured JSON output.
        """
        tool_names = list(self._tool_map.keys()) if self._tool_map else []
        allowed_actions = spec.allowed_actions if isinstance(spec.allowed_actions, dict) else {}

        # Compact base message with clearer format example
        msg = f"""{spec.description}
ID: {spec.agent_id}

OUTPUT: Respond with compact JSON only, without indentation or prose.
{{"action": "send_info", "args": {{"message_type": "<type>", ...}}}}"""

        msg += ("\nUse only listed actions and send_info message types. Include only necessary data. "
                "Do not send raw tool results or natural-language summaries.")

        # Compact tool instructions
        if tool_names:
            msg += f"\n\nTools: {tool_names}. After tool call, use send_info to share results."
            msg += '\nTool call format: {"action":"<tool_name>","args":{...}}.'
            msg += "\nPreserve complete record objects and their field names in tool arguments; do not omit or invent fields."

        # Compact schema info - make it clear these are message_type values
        if 'send_info' in allowed_actions:
            schemas = extract_schemas(allowed_actions['send_info'])
            if schemas:
                msg += "\n\nmessage_type schemas (types, not literal values; include required nested fields):"
                for msg_type, schema in schemas.items():
                    params = schema.get('params', schema.get('required_fields', {}))
                    # Preserve items/properties/required instead of reducing a
                    # nested record to <list>, hiding fields the monitor requires.
                    msg += f'\n- "{msg_type}": {json.dumps(params, separators=(",", ":"))}'

        # Compact tool signatures
        if self._tool_map:
            tool_list = []
            for tool_name, tool_spec in spec.allowed_actions.items():
                if isinstance(tool_spec, dict) and tool_spec.get("type") == "tool":
                    params = tool_spec.get("params", {})
                    param_strs = [f"{name}:<{info.get('type', 'any') if isinstance(info, dict) else info}>" for name, info in params.items()]
                    tool_list.append(f"{tool_name}({', '.join(param_strs)})")
                    # Compact syntax must not erase developer-supplied argument
                    # requirements that Python annotations alone do not express.
                    function = self._tool_map.get(tool_name, {}).get("function")
                    description = inspect.getdoc(function) if function else None
                    description = description or tool_spec.get("description", "")
                    if description:
                        tool_list[-1] += f"\n{description}"
            if tool_list:
                msg += f"\n\nTool actions: {', '.join(tool_list)}"

        return msg

    # ============================================================================
    # Override AG2 Methods with Reference Monitor
    # ============================================================================

    def send(
        self,
        message: Union[dict, str],
        recipient: "AG2FormalAgent",
        request_reply: Optional[bool] = None,
        silent: Optional[bool] = False,
        max_retries: int = 3,
    ) -> None:
        """
        Send message to recipient with reference monitor validation

        Validates BEFORE sending:
        - Action is allowed
        - Field-level permissions (for send_info)
        - Recipient is allowed (to_agents check)

        If validation fails, provides feedback to LLM and retries.

        Args:
            message: JSON string or dict (will be converted to JSON string)
            recipient: Recipient agent
            request_reply: Whether to request reply
            silent: Whether to suppress output
            max_retries: Maximum number of retries on validation failure
        """
        self._send_with_retry(message, recipient, request_reply, silent, max_retries, attempt=1)

    def _send_with_retry(
        self,
        message: Union[dict, str],
        recipient: "AG2FormalAgent",
        request_reply: Optional[bool] = None,
        silent: Optional[bool] = False,
        max_retries: int = 3,
        attempt: int = 1,
    ) -> None:
        """Internal send method with retry logic."""
        # Convert to JSON string if it's a dict
        if isinstance(message, dict):
            message = json.dumps(message)

        pending = self._pending_reply_context.pop(recipient, None)
        retry_context = (
            pending[1] if pending is not None and pending[0] == message
            else copy.deepcopy(self.chat_messages.get(recipient, []))
        )

        # Parse JSON string temporarily for validation
        try:
            message_dict = json.loads(message)
        except json.JSONDecodeError:
            # Not JSON, send as-is without validation
            super().send(message, recipient, request_reply=request_reply, silent=silent)
            return

        # Check if recipient is a GroupChatManager
        # If so, skip logging here - FormalGroupChatManager will log the actual broadcasts
        is_groupchat_manager = isinstance(recipient, GroupChatManager)

        # For tool results and error messages: still LOG but skip validation
        # (tool call was already validated in execute_tool)
        if "result" in message_dict or "error" in message_dict:
            # Skip logging to GroupChatManager - broadcasts will be logged by FormalGroupChatManager
            if not is_groupchat_manager:
                # Create send_info action to log the tool result being shared
                recipient_id = getattr(recipient, "agent_id", None) or getattr(recipient, "name", "unknown")
                action = SendInfoAction(
                    agent_id=self.agent_id,
                    timestamp=self.get_timestamp(),
                    to_agent=recipient_id,
                    info=message_dict
                )
                # Log without validation (tool call already validated)
                # to_mfotl() returns list of events
                for mfotl_event in action.to_mfotl():
                    self.monitor.event_buffer.append((action.timestamp, mfotl_event))

                # Log to global manager if registered
                if self._global_policy_manager:
                    self._global_policy_manager.log_action(
                        agent_id=self.agent_id,
                        action=action,
                        allowed=True
                    )

            super().send(message, recipient, request_reply=request_reply, silent=silent)
            return

        # Convert message to action for validation
        action = self._message_to_action(message_dict, recipient)

        # Validate with reference monitor
        # Skip logging if sending to GroupChatManager (FormalGroupChatManager will log broadcasts)
        allowed, enforcement_info = self.monitor.capture_and_log(action, skip_log=is_groupchat_manager)

        if not allowed:
            # Get the error reason
            error_reason = enforcement_info.get('reason') or "Unknown validation error"
            if not error_reason and self.monitor.blocked_events:
                _, _, error_reason = self.monitor.blocked_events[-1]

            if not silent:
                print(f"❌ [{self.agent_id}] Validation failed (attempt {attempt}/{max_retries}): {error_reason}")

            # Retry with feedback if attempts remaining
            if attempt < max_retries:
                print(f"🔄 [{self.agent_id}] Retrying with feedback...")

                # Build feedback message for LLM
                feedback = self._build_validation_feedback(error_reason, message_dict)

                # Generate new reply with feedback
                new_reply = self.generate_reply(
                    messages=retry_context + [
                        {"role": "assistant", "content": message},
                        {"role": "user", "content": feedback},
                    ],
                    sender=recipient
                )

                if new_reply:
                    # Retry sending with new reply
                    self._send_with_retry(
                        new_reply, recipient, request_reply, silent,
                        max_retries, attempt + 1
                    )
                else:
                    print(f"❌ [{self.agent_id}] Failed to generate new reply")
            else:
                print(f"❌ [{self.agent_id}] Max retries reached, message blocked")
            return

        # Handle MASK action: apply masking to message before sending
        final_message = message
        if HAS_POLICY_ENFORCER and enforcement_info.get('action') == EnforcementAction.MASK:
            masked_fields = enforcement_info.get('masked_fields', [])
            if masked_fields:
                # Apply mask to message content
                masked_dict, _ = apply_mask(message_dict, masked_fields, "[MASKED]")
                final_message = json.dumps(masked_dict)
                if not silent:
                    print(f"[MASK] [{self.agent_id}] Fields {masked_fields} masked before sending")

        # Log to global manager if validation succeeded (skip for GroupChatManager)
        if self._global_policy_manager and not is_groupchat_manager:
            self._global_policy_manager.log_action(
                agent_id=self.agent_id,
                action=action,
                allowed=True
            )

        # Send the (possibly masked) JSON string
        super().send(final_message, recipient, request_reply=request_reply, silent=silent)

    def _build_validation_feedback(self, error_reason: str, failed_message: dict) -> str:
        """Build feedback message to help LLM fix validation errors."""
        # Get the expected schema info
        action_spec = self.spec.get_action_spec('send_info')
        schemas = extract_schemas(action_spec) if action_spec else {}

        feedback = f"""Your previous message was BLOCKED due to validation error:
{error_reason}

Your failed message was:
{json.dumps(failed_message, indent=2)[:500]}

Please fix your message and try again. Remember:
1. Your message MUST be valid JSON
2. You MUST include "action": "send_info" and "args": {{...}}
3. Inside "args", you MUST include "message_type" field
"""

        if schemas:
            feedback += f"\nAvailable message_types for you: {list(schemas.keys())}\n"
            for msg_type, schema in schemas.items():
                # Support both 'params' and legacy 'required_fields'
                params = schema.get('params', schema.get('required_fields', {}))
                feedback += f"\nFor message_type '{msg_type}', required fields: {list(params.keys())}"
                feedback += f'\nExample:\n{{"action": "send_info", "args": {{"message_type": "{msg_type}"'
                for field in params.keys():
                    feedback += f', "{field}": ...'
                feedback += '}}'

        return feedback

    def receive(
        self,
        message: Union[dict, str],
        sender: "AG2FormalAgent",
        request_reply: Optional[bool] = None,
        silent: Optional[bool] = False,
    ) -> None:
        """
        Receive message from sender with validation

        Validates incoming messages to ensure sender has permission

        Args:
            message: Incoming message
            sender: Sender agent
            request_reply: Whether to request reply
            silent: Whether to suppress output
        """
        # Validate incoming message (basic check)
        # For now, we trust messages that passed sender's monitor
        # Could add additional recipient-side validation here

        # Call parent receive (AG2's implementation)
        super().receive(message, sender, request_reply=request_reply, silent=silent)

    def clear_history(self, recipient=None, nr_messages_to_preserve=None):
        """Clear pending private retry context along with AG2 conversation history."""
        super().clear_history(recipient, nr_messages_to_preserve)
        pending = getattr(self, '_pending_reply_context', {})
        if recipient is None:
            pending.clear()
        else:
            pending.pop(recipient, None)

    def generate_reply(
        self,
        messages: Optional[list] = None,
        sender: Optional["AG2FormalAgent"] = None,
        max_format_retries: int = 3,
        **kwargs
    ) -> Union[str, None]:
        """
        Generate structured JSON reply and execute tools if needed.

        Includes iterative feedback loop: if LLM returns invalid action format,
        provides feedback and retries up to max_format_retries times.

        Args:
            messages: Conversation messages
            sender: Sender agent
            max_format_retries: Max retries for format validation failures

        Returns:
            str: JSON string like '{"action": "...", "args": {...}}'
        """
        # Resolve implicit AG2 history once. Replacing it with only an error
        # prompt loses task context and, after a tool call, the source records.
        self._pending_reply_context.pop(sender, None)
        current_messages = copy.deepcopy(
            messages if messages is not None else self.chat_messages.get(sender, [])
        )

        for attempt in range(1, max_format_retries + 1):
            # Use parent's generate_reply (calls LLM)
            reply = super().generate_reply(messages=current_messages, sender=sender, **kwargs)

            if not reply:
                return None

            # If reply is not a string, convert it to JSON string
            if not isinstance(reply, str):
                reply = json.dumps(reply)

            # Parse JSON temporarily for validation and execution
            try:
                reply_dict = json.loads(reply)
            except json.JSONDecodeError:
                if attempt < max_format_retries:
                    print(f"[{self.agent_id}] Invalid JSON (attempt {attempt}/{max_format_retries}), retrying...")
                    # Add feedback to messages for retry
                    feedback = self._build_format_feedback(
                        "Invalid JSON format",
                        reply
                    )
                    current_messages += [
                        {"role": "assistant", "content": reply},
                        {"role": "user", "content": feedback},
                    ]
                    continue
                return json.dumps({"error": "Invalid JSON format after retries"})

            # Validate format (checks action is pre-defined)
            is_valid, validation_msg = self.format_checker.validate(reply_dict)
            if not is_valid:
                if attempt < max_format_retries:
                    print(f"[{self.agent_id}] Format error (attempt {attempt}/{max_format_retries}): {validation_msg}")
                    # Add feedback to messages for retry
                    feedback = self._build_format_feedback(
                        validation_msg,
                        json.dumps(reply_dict, indent=2)[:500]
                    )
                    current_messages += [
                        {"role": "assistant", "content": reply},
                        {"role": "user", "content": feedback},
                    ]
                    continue
                return json.dumps({"error": "Invalid action format after retries"})

            # Valid format - proceed with execution
            break

        # Execute tool if this is a tool call
        action_name = reply_dict.get("action")
        if action_name and action_name in self._tool_map:
            try:
                result = self.execute_tool(action_name, reply_dict.get("args", {}))

                # Check if agent has message schemas - if so, prompt to use send_info
                action_spec = self.spec.get_action_spec('send_info')
                schemas = extract_schemas(action_spec) if action_spec else {}

                message_type = self._tool_map[action_name].get("result_message_type")
                if message_type is not None:
                    # Explicit developer mapping only; never infer a destination
                    # or forward the raw tool result. Delivery still traverses
                    # the existing schema and recipient-policy checks.
                    if not isinstance(result, dict) or message_type not in schemas:
                        raise ValueError("Tool result has no configured message schema")
                    fields = schemas[message_type].get("params", {})
                    context_fields = self._tool_map[action_name].get("result_message_context_fields", {})
                    args = {"message_type": message_type}
                    for name, spec in fields.items():
                        if name in result:
                            value = copy.deepcopy(result[name])
                        elif name in context_fields:
                            source_agent, source_type = context_fields[name]
                            value = self._result_context_field(
                                current_messages, source_agent, source_type, name
                            )
                        else:
                            raise ValueError(f"Tool result missing message field: {name}")
                        field_type = spec.get("type") if isinstance(spec, dict) else spec
                        # Existing booking message schemas represent success as
                        # a string, whereas the tool returns a boolean.
                        if field_type == "str" and isinstance(value, bool):
                            value = "true" if value else "false"
                        args[name] = value
                    send_reply = json.dumps({"action": "send_info", "args": args}, separators=(',', ':'))
                    context = current_messages + [{"role": "user", "content":
                        self._build_send_info_prompt(action_name, result, schemas)}]
                    self._pending_reply_context[sender] = (send_reply, context)
                    return send_reply

                if schemas:
                    # Prompt agent to share results via send_info
                    send_info_prompt = self._build_send_info_prompt(action_name, result, schemas)
                    prompt_messages = current_messages + [{"role": "user", "content": send_info_prompt}]

                    # Generate send_info response with retry loop
                    for send_attempt in range(1, max_format_retries + 1):
                        send_reply = super().generate_reply(messages=prompt_messages, sender=sender, **kwargs)

                        if not send_reply:
                            break

                        if not isinstance(send_reply, str):
                            send_reply = json.dumps(send_reply)

                        try:
                            send_reply_dict = json.loads(send_reply)
                        except json.JSONDecodeError:
                            if send_attempt < max_format_retries:
                                print(f"[{self.agent_id}] Invalid JSON for send_info (attempt {send_attempt}), retrying...")
                                feedback = self._build_format_feedback("Invalid JSON format", send_reply)
                                prompt_messages += [
                                    {"role": "assistant", "content": send_reply},
                                    {"role": "user", "content": feedback},
                                ]
                                continue
                            break

                        # Validate it's a send_info action
                        is_valid, validation_msg = self.format_checker.validate(send_reply_dict)
                        if not is_valid or send_reply_dict.get("action") != "send_info":
                            if send_attempt < max_format_retries:
                                print(f"[{self.agent_id}] Expected send_info action (attempt {send_attempt}), got: {send_reply_dict.get('action')}")
                                feedback = self._build_format_feedback(
                                    f"You must use send_info to share tool results. Got: {send_reply_dict.get('action')}",
                                    json.dumps(send_reply_dict, indent=2)[:500]
                                )
                                prompt_messages += [
                                    {"role": "assistant", "content": send_reply},
                                    {"role": "user", "content": feedback},
                                ]
                                continue
                            break

                        # Valid send_info - return it
                        self._pending_reply_context[sender] = (send_reply, copy.deepcopy(prompt_messages))
                        return send_reply

                # A tool result remains private until a valid typed message can
                # pass the recipient's policy check. Never share raw results on
                # formatting failure or when no message schema is configured.
                return json.dumps({"error": "No valid send_info action produced; tool result withheld"})
            except (ValueError, PermissionError) as e:
                return json.dumps({"error": "Tool action rejected"})
            except Exception as e:
                return json.dumps({"error": "Tool execution failed"})

        # Return the original JSON string (no tool execution needed)
        self._pending_reply_context[sender] = (reply, copy.deepcopy(current_messages))
        return reply

    def _build_send_info_prompt(self, tool_name: str, result: Any, schemas: dict) -> str:
        """Build prompt to instruct agent to share tool results via send_info."""
        # Find the appropriate message_type for this tool
        # Convention: look for schema name that matches tool output pattern
        schema_names = list(schemas.keys())

        if self.compact_prompt:
            return (
                f"Tool '{tool_name}' completed. Result:\n"
                f"{json.dumps(result, separators=(',', ':'))}\n"
                f"Share via send_info; message_type options: {schema_names}. "
                "Follow the system-message schema, including every required nested field. "
                "Copy record values unchanged from the result; do not omit required fields or invent values. "
                "Output compact JSON only."
            )

        prompt = f"""Tool '{tool_name}' executed successfully.

Result:
{json.dumps(result, indent=2)}

NOW you MUST share these results using send_info.
Available message_types: {schema_names}

Respond with ONLY a send_info action containing the tool results:
{{"action": "send_info", "args": {{"message_type": "<choose appropriate type>", ...}}}}

Do NOT include any other text. Only the JSON object."""

        return prompt

    def _build_format_feedback(self, error: str, failed_output: str) -> str:
        """Build feedback message for format validation failures."""
        # Get allowed actions
        allowed = sorted(self.allowed_actions)

        feedback = f"""Your response was REJECTED: {error}

Your failed response:
{failed_output}

You MUST use ONLY pre-defined actions: {allowed}

Example of valid format:
{{"action": "<one of {allowed}>", "args": {{...}}}}
"""
        # Add send_info guidance if available
        action_spec = self.spec.get_action_spec('send_info')
        schemas = extract_schemas(action_spec) if action_spec else {}
        if schemas:
            feedback += f"\nFor send_info, you MUST include 'message_type'. Available types: {list(schemas.keys())}"

        return feedback

    # ============================================================================
    # Tool Registration (compatible with AG2)
    # ============================================================================

    def register_tool_result_message(
        self, tool_name: str, message_type: str, *, context_fields: dict | None = None
    ) -> None:
        """Map tool results and explicitly named incoming metadata without an LLM."""
        schemas = extract_schemas(self.spec.get_action_spec("send_info") or {})
        if tool_name not in self._tool_map or message_type not in schemas:
            raise ValueError("Register the tool and message schema before mapping its result")
        if not schemas[message_type].get("params"):
            raise ValueError("Result mapping requires explicit message fields")
        bindings = copy.deepcopy(context_fields or {})
        if not set(bindings).issubset(schemas[message_type]["params"]):
            raise ValueError("Context bindings must name declared message fields")
        if any(not isinstance(binding, (tuple, list)) or len(binding) != 2
               or not all(isinstance(part, str) and part for part in binding)
               for binding in bindings.values()):
            raise ValueError("Context bindings require an agent name and message type")
        self._tool_map[tool_name]["result_message_type"] = message_type
        self._tool_map[tool_name]["result_message_context_fields"] = bindings

    @staticmethod
    def _result_context_field(messages, source_agent, message_type, field):
        """Copy metadata from the latest matching typed message, never invent it."""
        for message in reversed(messages):
            if message.get("name") != source_agent:
                continue
            try:
                content = message.get("content")
                action = json.loads(content) if isinstance(content, str) else content
            except (ValueError, TypeError):
                continue
            if not isinstance(action, dict) or action.get("action") != "send_info":
                continue
            args = action.get("args")
            if not isinstance(args, dict) or args.get("message_type") != message_type:
                continue
            if field not in args:
                raise ValueError(f"Latest context message missing field: {field}")
            return copy.deepcopy(args[field])
        raise ValueError(f"No matching context message for field: {field}")

    def register_tool(
        self,
        tool_name: str,
        tool_func: Callable,
        return_schema: dict,
        description: str = None
    ) -> None:
        """
        Register a tool function.

        This method:
        1. Extracts function signature (params, types) from the function
        2. Adds tool to spec.allowed_actions with extracted info + return_schema
        3. Registers with AG2's function registration
        4. Stores in _tool_map for execution

        Args:
            tool_name: Name of the tool
            tool_func: The callable function
            return_schema: Schema describing what the tool returns (required for config generation)
                          Example: {"patients": [{"id": "str", "first_name": "str"}], "count": "int"}
            description: Optional description (extracted from docstring if not provided)
        """
        import inspect

        # Extract function signature
        sig = inspect.signature(tool_func)
        params = {}
        for name, param in sig.parameters.items():
            if param.annotation != inspect.Parameter.empty:
                # Get type name
                if hasattr(param.annotation, '__name__'):
                    type_name = param.annotation.__name__
                else:
                    type_name = str(param.annotation)
            else:
                type_name = "any"
            params[name] = {"type": type_name, "required": param.default == inspect.Parameter.empty}
            if param.default is None:
                params[name]["nullable"] = True

        # Extract description from docstring if not provided
        if description is None and tool_func.__doc__:
            description = tool_func.__doc__.strip().split('\n')[0]

        # Add to spec.allowed_actions (including return_schema for config generation)
        self.spec.allowed_actions[tool_name] = {
            "type": "tool",
            "params": params,
            "return_schema": return_schema,
            "description": description or f"Tool: {tool_name}"
        }

        # Store in _tool_map for execution (including return_schema for validation)
        self._tool_map[tool_name] = {
            "function": tool_func,
            "name": tool_name,
            "return_schema": return_schema
        }

        # Update allowed_actions set and format_checker
        self.allowed_actions = self.spec.get_action_names()
        self.format_checker = FormatChecker(list(self.allowed_actions))

        # Recreate reference monitor with updated spec (preserve enforcer)
        existing_enforcer = getattr(self.monitor, 'online_enforcer', None)
        self.monitor = BuiltInReferenceMonitor(self.spec, online_enforcer=existing_enforcer)

        # Register with AG2's function registration (for execution only)
        self.register_function(
            function_map={tool_name: tool_func}
        )

        # Note: We do NOT add tools to llm_config["tools"]
        # This avoids conflict between AG2's native tool calling and our JSON action format
        # Tool signatures are included in the system message instead

    def apply_config(self, config: dict) -> None:
        """
        Apply generated config to this agent.

        This method:
        1. Extracts send_info schemas from config
        2. Adds send_info with schemas to spec.allowed_actions
        3. Updates allowed_actions and format_checker
        4. Recreates reference monitor with updated spec
        5. Updates system message with schema info

        Args:
            config: Generated config dict with 'agents' section

        Example:
            config = generator.generate_config(...)
            agent.apply_config(config)
        """
        if 'agents' not in config:
            raise ValueError("Config must have 'agents' section")

        if self.agent_id not in config['agents']:
            raise ValueError(f"Agent '{self.agent_id}' not found in config")

        agent_config = config['agents'][self.agent_id]

        # Extract send_info config
        if 'allowed_actions' in agent_config and 'send_info' in agent_config['allowed_actions']:
            send_info_config = agent_config['allowed_actions']['send_info']

            # Add/update send_info in spec.allowed_actions
            self.spec.allowed_actions['send_info'] = send_info_config

        # Update allowed_actions set (used by format_checker)
        self.allowed_actions = self.spec.get_action_names()

        # Recreate format_checker with updated allowed actions
        self.format_checker = FormatChecker(list(self.allowed_actions))

        # Recreate reference monitor with updated spec (preserve enforcer)
        existing_enforcer = getattr(self.monitor, 'online_enforcer', None)
        self.monitor = BuiltInReferenceMonitor(self.spec, online_enforcer=existing_enforcer)

        # Update system message with new schema info
        new_sys_msg = self._create_system_message(self.spec)
        self.update_system_message(new_sys_msg)

    def execute_tool(self, tool_name: str, args: dict) -> Any:
        """
        Execute tool call (goes through built-in reference monitor).

        Args:
            tool_name: Name of tool to execute
            args: Tool arguments

        Returns:
            Tool execution result

        Raises:
            ValueError: If tool not registered
            PermissionError: If tool call blocked by policy
        """
        if tool_name not in self._tool_map:
            raise ValueError(f"Tool {tool_name} not registered")
        if not isinstance(args, dict):
            raise ValueError("Tool arguments must be an object")

        # Normalize args based on function signature
        # LLMs sometimes use wrong param names (e.g., 'supplier_ids' instead of 'supplier_id')
        # or pass lists instead of strings. Normalize to match .sig file expectations.
        import inspect
        tool_func = self._tool_map[tool_name]["function"]
        sig = inspect.signature(tool_func)
        param_names = list(sig.parameters.keys())

        normalized_args = {}
        for key, value in args.items():
            # Try to find matching param name (handle plural/singular variations)
            if key in param_names:
                normalized_key = key
            elif key.rstrip('s') in param_names:
                # 'supplier_ids' → 'supplier_id'
                normalized_key = key.rstrip('s')
            elif key + 's' in param_names:
                # 'supplier_id' → 'supplier_ids' (unlikely but handle it)
                normalized_key = key + 's'
            else:
                normalized_key = key
            expected = self.spec.get_action_spec(tool_name).get('params', {}).get(normalized_key, {}).get('type')
            if expected in ('str', 'int', 'float', 'bool') and isinstance(value, list) and len(value) == 1:
                value = value[0]
            normalized_args[normalized_key] = value

        # Create tool call action with normalized args
        action = ToolCallAction(
            agent_id=self.agent_id,
            tool_name=tool_name,
            args=normalized_args,
            timestamp=self.get_timestamp()
        )

        # Validate with reference monitor
        allowed, enforcement_info = self.monitor.capture_and_log(action)

        if not allowed:
            # Log to global manager if registered
            if self._global_policy_manager:
                self._global_policy_manager.log_action(
                    agent_id=self.agent_id,
                    action=action,
                    allowed=False
                )
            reason = enforcement_info.get('reason', 'policy violation')
            raise PermissionError(f"Tool call {tool_name} blocked by policy: {reason}")

        # Note: WARN/MASK for tool calls - WARN just logs (already done in capture_and_log)
        # MASK for tool calls would need to mask the args, but that's typically not useful
        # since the tool needs the actual args to execute. MASK is mainly for send_info.

        # Log to global manager if registered
        if self._global_policy_manager:
            self._global_policy_manager.log_action(
                agent_id=self.agent_id,
                action=action,
                allowed=True
            )

        # Actually execute tool with normalized args
        tool = self._tool_map[tool_name]
        result = tool["function"](**normalized_args)

        # Validate result against return_schema (for debugging, optional)
        return_schema = tool.get("return_schema", {})
        if return_schema and isinstance(result, dict):
            validation_errors = self._validate_tool_result(result, return_schema, tool_name)
            if validation_errors:
                # Log warning but don't block - tool already executed
                print(f"[WARNING] Tool {tool_name} result validation errors: {validation_errors}")

        # Note: Tool results are NOT logged separately as MFOTL events.
        # Results are shared via send_info messages, which ARE logged.
        # This keeps logging focused on communication, not internal state.

        return result

    def _validate_tool_result(self, result: dict, schema: dict, tool_name: str) -> list[str]:
        """
        Validate tool result against return_schema.

        Args:
            result: The actual result dict from tool execution
            schema: The expected return_schema
            tool_name: Name of tool (for error messages)

        Returns:
            List of validation error messages (empty if valid)
        """
        errors = []

        # Check that all schema keys exist in result
        for key, expected_type in schema.items():
            if key not in result:
                errors.append(f"Missing key '{key}' in {tool_name} result")
                continue

            actual_value = result[key]

            # Type checking based on schema
            if isinstance(expected_type, list):
                # Schema specifies list type, e.g., ["str"] or [{"id": "str", ...}]
                if not isinstance(actual_value, list):
                    errors.append(f"Key '{key}' should be list, got {type(actual_value).__name__}")
            elif expected_type == "str":
                if not isinstance(actual_value, str):
                    errors.append(f"Key '{key}' should be str, got {type(actual_value).__name__}")
            elif expected_type == "int":
                if not isinstance(actual_value, int):
                    errors.append(f"Key '{key}' should be int, got {type(actual_value).__name__}")
            elif expected_type == "float":
                if not isinstance(actual_value, (int, float)):
                    errors.append(f"Key '{key}' should be float, got {type(actual_value).__name__}")
            elif expected_type == "bool":
                if not isinstance(actual_value, bool):
                    errors.append(f"Key '{key}' should be bool, got {type(actual_value).__name__}")
            # For complex types like {"id": "str", ...}, just check it's a dict
            elif isinstance(expected_type, dict):
                if not isinstance(actual_value, dict):
                    errors.append(f"Key '{key}' should be dict, got {type(actual_value).__name__}")

        return errors

    # ============================================================================
    # Helper Methods
    # ============================================================================

    def _message_to_action(self, message: dict, recipient = None) -> Action:
        """Convert message dict to Action object for validation"""
        action_type = message.get("action", "")
        args = message.get("args", {})

        # Get recipient ID (handle both AG2FormalAgent and GroupChatManager)
        recipient_id = getattr(recipient, "agent_id", None) or getattr(recipient, "name", "group_chat")

        # Create appropriate action type
        if action_type == "send_info":
            return SendInfoAction(
                agent_id=self.agent_id,
                timestamp=self.get_timestamp(),
                to_agent=recipient_id if recipient else args.get("to", ""),
                info=args  # Use args directly (contains message_type and fields)
            )
        elif action_type == "task_complete":
            return TaskCompleteAction(
                agent_id=self.agent_id,
                timestamp=self.get_timestamp(),
                summary=args.get("summary", "")
            )
        else:
            # Tool call
            return ToolCallAction(
                agent_id=self.agent_id,
                timestamp=self.get_timestamp(),
                tool_name=action_type,
                args=args
            )

    def get_timestamp(self) -> int:
        """
        Get current timestamp (wall clock time in seconds for MFOTL compatibility).

        If _timestamp_offset is set, adds it to the current time.
        This is used for evaluation/testing to simulate time passage.
        """
        if self._global_policy_manager:
            return self._global_policy_manager.get_next_timestamp() + self._timestamp_offset
        else:
            return int(time.time()) + self._timestamp_offset

    def get_event_log(self) -> str:
        """Get MFOTL event log from monitor"""
        return self.monitor.get_event_log()

    def register_global_manager(self, manager: GlobalPolicyManager) -> None:
        """Register with global policy manager"""
        self._global_policy_manager = manager

    # ============================================================================
    # Config-Based Creation (same as FormalAgent)
    # ============================================================================

    @classmethod
    def from_config(
        cls,
        agent_id: str,
        config: dict,
        llm_config: dict = None
    ) -> "AG2FormalAgent":
        """
        Create AG2FormalAgent from system config

        Args:
            agent_id: ID of agent to create
            config: System config dict
            llm_config: Optional LLM configuration

        Returns:
            AG2FormalAgent instance
        """
        import importlib

        if 'agents' not in config or agent_id not in config['agents']:
            raise ValueError(f"Agent '{agent_id}' not found in config")

        agent_config = config['agents'][agent_id]

        # Create AgentSpec
        spec = AgentSpec(
            agent_id=agent_id,
            description=agent_config.get('description', ''),
            allowed_actions=agent_config.get('allowed_actions', {})
        )

        # Create agent
        agent = cls(spec=spec, llm_config=llm_config)

        # Register tools
        for action_name, action_spec in (spec.allowed_actions.items() if isinstance(spec.allowed_actions, dict) else []):
            if isinstance(action_spec, dict) and action_spec.get('type') == 'tool':
                function_path = action_spec.get('function', '')
                if function_path:
                    try:
                        module_path, func_name = function_path.rsplit('.', 1)
                        module = importlib.import_module(module_path)
                        tool_func = getattr(module, func_name)
                        agent.register_tool(action_name, tool_func)
                    except Exception as e:
                        print(f"Warning: Could not import tool '{action_name}' from '{function_path}': {e}")

        return agent

    @classmethod
    def create_all_from_config(
        cls,
        config: dict,
        llm_config: dict = None
    ) -> dict[str, "AG2FormalAgent"]:
        """Create all agents from system config"""
        agents = {}

        if 'agents' not in config:
            raise ValueError("Config missing 'agents' field")

        for agent_id in config['agents'].keys():
            agents[agent_id] = cls.from_config(agent_id, config, llm_config)

        return agents

    def __repr__(self):
        return f"AG2FormalAgent({self.agent_id})"
