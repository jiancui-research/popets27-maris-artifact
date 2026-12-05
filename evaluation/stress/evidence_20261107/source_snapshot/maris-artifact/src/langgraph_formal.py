"""
LangGraph Formal Agent - Formal Verification for LangGraph Workflows

Provides formal verification capabilities for LangGraph similar to AG2FormalAgent:
- Reference monitor for action validation
- MFOTL event logging
- Policy enforcement (BLOCK/WARN/MASK)
- Schema validation with retry loop

Key differences from AG2:
- Graph structure is fixed at compile time (edges defined in code)
- "send_info" is interpreted as structured output (recipient determined by edge)
- Verification happens at edges (between nodes) and during tool execution

Components:
- NodeSpec: Node schema from YAML (same format as AG2)
- MFOTLLogger: Collects events with timestamps
- FormalNode: Wraps node functions with validation + logging
- FormalToolNode: Wraps tool execution with policy check
- EdgeMonitor: Logs send_X events at edge transitions
- FormalStateGraph: Builder helper to wire everything together

Compatible with existing AG2 YAML configs and .sig files.
"""

import json
import time
import os
from typing import Any, Callable, Optional, TypeVar, Union
from dataclasses import dataclass, field
from functools import wraps

# LangGraph imports
from langgraph.graph import StateGraph, START, END
from langgraph.graph.state import CompiledStateGraph
from langchain_core.messages import BaseMessage, AIMessage, HumanMessage, ToolMessage
from langchain_core.language_models import BaseChatModel
from langchain_core.tools import BaseTool

# Try to import ToolNode from prebuilt
try:
    from langgraph.prebuilt import ToolNode
    HAS_TOOLNODE = True
except ImportError:
    ToolNode = None
    HAS_TOOLNODE = False

# Import our enforcer (reuse from AG2)
try:
    from .online_enforcer import (
        PolicyEnforcer,
        OnlineEnforcer,
        MultiPolicyEnforcer,
        EnforcementAction,
        EnforcementResult,
    )
    HAS_ENFORCER = True
except ImportError:
    PolicyEnforcer = None
    OnlineEnforcer = None
    MultiPolicyEnforcer = None
    EnforcementAction = None
    EnforcementResult = None
    HAS_ENFORCER = False


# Type alias for enforcers
EnforcerType = Union["PolicyEnforcer", "OnlineEnforcer", "MultiPolicyEnforcer", None]


# ============================================================================
# Helper: Extract schemas from send_info config (same as AG2)
# ============================================================================

def extract_schemas(action_spec: dict) -> dict:
    """
    Extract message schemas from action_spec.

    Supports two formats:
    1. Old format: schemas nested under 'message_schemas' key
    2. New format: schemas directly in action_spec

    Returns:
        dict mapping message_type name to schema definition
    """
    if not isinstance(action_spec, dict):
        return {}

    if 'message_schemas' in action_spec:
        return action_spec.get('message_schemas', {})

    schemas = {}
    for key, value in action_spec.items():
        if isinstance(value, dict) and ('params' in value or 'required_fields' in value or 'description' in value):
            schemas[key] = value
    return schemas


# ============================================================================
# NodeSpec - Node Schema (from YAML, same format as AG2)
# ============================================================================

@dataclass
class NodeSpec:
    """
    Specification for a LangGraph node.

    Equivalent to AgentSpec in AG2. Loaded from the same YAML format.
    """
    node_id: str
    description: str
    output_schemas: dict = field(default_factory=dict)  # message_type -> {params: {...}}
    tools: dict = field(default_factory=dict)  # tool_name -> {params, return_schema}

    @classmethod
    def from_yaml_config(cls, node_id: str, config: dict) -> "NodeSpec":
        """
        Load NodeSpec from YAML config (same format as AG2).

        Args:
            node_id: The node/agent ID
            config: Full YAML config dict with 'agents' section

        Returns:
            NodeSpec instance
        """
        if "agents" not in config or node_id not in config["agents"]:
            raise ValueError(f"Node '{node_id}' not found in config")

        agent_config = config["agents"][node_id]
        allowed_actions = agent_config.get("allowed_actions", {})

        # Extract send_info schemas (output schemas)
        send_info = allowed_actions.get("send_info", {})
        output_schemas = extract_schemas(send_info)

        # Extract tools
        tools = {}
        for name, spec in allowed_actions.items():
            if isinstance(spec, dict) and spec.get("type") == "tool":
                tools[name] = spec

        return cls(
            node_id=node_id,
            description=agent_config.get("description", ""),
            output_schemas=output_schemas,
            tools=tools
        )

    def get_output_schema_names(self) -> list[str]:
        """Get list of valid message_type names"""
        return list(self.output_schemas.keys())

    def get_schema_prompt(self) -> str:
        """
        Generate a prompt describing the required output schema.

        Returns a string that can be injected into the LLM system prompt
        to enforce the schema.
        """
        if not self.output_schemas:
            return ""

        lines = [
            "IMPORTANT: You MUST respond with valid JSON matching one of these schemas:",
            ""
        ]

        for msg_type, schema in self.output_schemas.items():
            desc = schema.get("description", "")
            params = schema.get("params", schema.get("required_fields", {}))

            lines.append(f"Option: message_type = \"{msg_type}\"")
            if desc:
                lines.append(f"  Description: {desc}")
            lines.append("  Required fields:")

            for field_name, field_spec in params.items():
                field_type = field_spec.get("type", "str") if isinstance(field_spec, dict) else field_spec
                lines.append(f"    - {field_name}: {field_type}")

            # Show example
            example = {"message_type": msg_type}
            for field_name, field_spec in params.items():
                field_type = field_spec.get("type", "str") if isinstance(field_spec, dict) else field_spec
                if field_type in ("str", "string"):
                    example[field_name] = f"<{field_name}>"
                elif field_type in ("int", "integer"):
                    example[field_name] = 0
                elif field_type == "list":
                    example[field_name] = []
                elif field_type == "bool":
                    example[field_name] = True
                else:
                    example[field_name] = f"<{field_name}>"

            lines.append(f"  Example: {json.dumps(example)}")
            lines.append("")

        lines.append("Respond with ONLY valid JSON, no other text.")
        return "\n".join(lines)

    def validate_output(self, parsed: dict) -> tuple[bool, str]:
        """
        Validate parsed output against schemas with type checking.

        Args:
            parsed: Parsed output dict with 'message_type' and fields

        Returns:
            (is_valid, error_message)
        """
        if not parsed or not isinstance(parsed, dict):
            return False, "Output must be a dict"

        message_type = parsed.get("message_type")
        if not message_type:
            return False, f"Missing 'message_type'. Available: {self.get_output_schema_names()}"

        if message_type not in self.output_schemas:
            return False, f"Invalid message_type '{message_type}'. Available: {self.get_output_schema_names()}"

        schema = self.output_schemas[message_type]
        params = schema.get("params", schema.get("required_fields", {}))

        for field_name, field_spec in params.items():
            if field_name not in parsed:
                return False, f"Missing required field '{field_name}' for message_type '{message_type}'"

            # Type checking
            expected_type = field_spec.get("type", "str") if isinstance(field_spec, dict) else field_spec
            value = parsed[field_name]

            # Handle None values
            if value is None:
                return False, f"Field '{field_name}' cannot be null"

            # Type validation
            type_valid, type_error = self._check_type(field_name, value, expected_type)
            if not type_valid:
                return False, type_error

        return True, ""

    def _check_type(self, field_name: str, value: Any, expected_type: str) -> tuple[bool, str]:
        """
        Check if value matches expected type.

        Returns:
            (is_valid, error_message)
        """
        expected_type = expected_type.lower()

        if expected_type in ("str", "string"):
            if not isinstance(value, str):
                return False, f"Field '{field_name}' should be str, got {type(value).__name__} ({repr(value)[:50]})"

        elif expected_type in ("int", "integer"):
            if not isinstance(value, int) or isinstance(value, bool):
                # Try to be helpful if it's a string that could be int
                if isinstance(value, str) and value.isdigit():
                    return False, f"Field '{field_name}' should be int, got str. Use {value} not \"{value}\""
                return False, f"Field '{field_name}' should be int, got {type(value).__name__}"

        elif expected_type in ("float", "number"):
            if not isinstance(value, (int, float)) or isinstance(value, bool):
                return False, f"Field '{field_name}' should be number, got {type(value).__name__}"

        elif expected_type in ("bool", "boolean"):
            if not isinstance(value, bool):
                return False, f"Field '{field_name}' should be bool, got {type(value).__name__}"

        elif expected_type == "list":
            if not isinstance(value, list):
                return False, f"Field '{field_name}' should be list, got {type(value).__name__}"

        elif expected_type == "dict":
            if not isinstance(value, dict):
                return False, f"Field '{field_name}' should be dict, got {type(value).__name__}"

        elif expected_type.startswith("list["):
            # e.g., "list[str]", "list[int]"
            if not isinstance(value, list):
                return False, f"Field '{field_name}' should be list, got {type(value).__name__}"

            # Extract inner type
            inner_type = expected_type[5:-1]  # "list[str]" -> "str"
            for i, item in enumerate(value):
                item_valid, item_error = self._check_type(f"{field_name}[{i}]", item, inner_type)
                if not item_valid:
                    return False, item_error

        return True, ""


# ============================================================================
# MFOTLLogger - Collect Events with Timestamps
# ============================================================================

class MFOTLLogger:
    """
    Collects MFOTL events with timestamps.

    Same event format as AG2 for compatibility with existing policies.
    """

    def __init__(self, verbose: bool = False):
        """
        Args:
            verbose: If True, log low-level events (node_execute, state_write,
                     edge_transition, message_received). If False, only log
                     business events (send_X, tool calls, tool_result).
        """
        self.events: list[tuple[int, str]] = []
        self._start_time = int(time.time())
        self.verbose = verbose
        # Track last executed node for direct edge logging
        self._last_executed_node: str | None = None
        # Direct edges to monitor (set by FormalStateGraph)
        self._direct_edges: set[tuple[str, str]] = set()

    def get_timestamp(self) -> int:
        """Get current timestamp"""
        return int(time.time())

    def log_node_execute(self, node_id: str, timestamp: int = None) -> str | None:
        """
        Log when a node starts executing.

        Also logs direct edge transitions if this node is the destination
        of a direct edge from the last executed node.

        Args:
            node_id: Node/agent ID
            timestamp: Optional timestamp

        Returns:
            The event string that was logged, or None if verbose=False
        """
        if timestamp is None:
            timestamp = self.get_timestamp()

        # Check if this is a direct edge transition (only log if verbose)
        if self.verbose and self._last_executed_node and (self._last_executed_node, node_id) in self._direct_edges:
            self.log_edge_transition(self._last_executed_node, node_id, timestamp)

        # Update last executed node (always track, even if not logging)
        self._last_executed_node = node_id

        # Only log if verbose mode
        if not self.verbose:
            return None

        event = f'node_execute("{node_id}")'
        self.log(event, timestamp)
        return event

    def log_tool_result(
        self,
        agent: str,
        tool_name: str,
        result_summary: str,
        timestamp: int = None
    ) -> str | None:
        """
        Log when a tool returns a result.

        Only logged if verbose=True.

        Args:
            agent: Agent/node that called the tool
            tool_name: Name of the tool
            result_summary: Summary or hash of the result
            timestamp: Optional timestamp

        Returns:
            The event string that was logged, or None if verbose=False
        """
        if not self.verbose:
            return None

        if timestamp is None:
            timestamp = self.get_timestamp()

        # Escape and truncate result summary
        escaped = result_summary.replace('"', "'")[:200]
        event = f'tool_result("{agent}","{tool_name}","{escaped}")'
        self.log(event, timestamp)
        return event

    def log_edge_transition(
        self,
        from_node: str,
        to_node: str,
        timestamp: int = None
    ) -> str | None:
        """
        Log an edge transition (for flows without structured message_type).

        Only logged if verbose=True.

        Args:
            from_node: Source node ID
            to_node: Destination node ID
            timestamp: Optional timestamp

        Returns:
            The event string that was logged, or None if verbose=False
        """
        if not self.verbose:
            return None

        if timestamp is None:
            timestamp = self.get_timestamp()

        event = f'edge_transition("{from_node}","{to_node}")'
        self.log(event, timestamp)
        return event

    def log_state_read(
        self,
        node_id: str,
        field_name: str,
        value_summary: str = "",
        timestamp: int = None
    ) -> str | None:
        """
        Log when a node reads from shared state.

        Only logged if verbose=True.

        Args:
            node_id: Node reading the state
            field_name: State field being read
            value_summary: Summary/hash of value (optional)
            timestamp: Optional timestamp

        Returns:
            The event string that was logged, or None if verbose=False
        """
        if not self.verbose:
            return None

        if timestamp is None:
            timestamp = self.get_timestamp()

        escaped = value_summary.replace('"', "'")[:100] if value_summary else ""
        event = f'state_read("{node_id}","{field_name}","{escaped}")'
        self.log(event, timestamp)
        return event

    def log_state_write(
        self,
        node_id: str,
        field_name: str,
        value_summary: str = "",
        timestamp: int = None
    ) -> str | None:
        """
        Log when a node writes to shared state.

        Only logged if verbose=True.

        Args:
            node_id: Node writing the state
            field_name: State field being written
            value_summary: Summary/hash of value (optional)
            timestamp: Optional timestamp

        Returns:
            The event string that was logged, or None if verbose=False
        """
        if not self.verbose:
            return None

        if timestamp is None:
            timestamp = self.get_timestamp()

        escaped = value_summary.replace('"', "'")[:100] if value_summary else ""
        event = f'state_write("{node_id}","{field_name}","{escaped}")'
        self.log(event, timestamp)
        return event

    def log_message_received(
        self,
        node_id: str,
        message_type: str,
        from_node: str = "",
        timestamp: int = None
    ) -> str | None:
        """
        Log when a node processes/receives a message from state.

        Only logged if verbose=True.

        Args:
            node_id: Node receiving the message
            message_type: Type of message (e.g., "ToolMessage", "AIMessage")
            from_node: Source node if known
            timestamp: Optional timestamp

        Returns:
            The event string that was logged, or None if verbose=False
        """
        if not self.verbose:
            return None

        if timestamp is None:
            timestamp = self.get_timestamp()

        event = f'message_received("{node_id}","{message_type}","{from_node}")'
        self.log(event, timestamp)
        return event

    def log(self, event: str, timestamp: int = None):
        """Log an MFOTL event"""
        if timestamp is None:
            timestamp = self.get_timestamp()
        self.events.append((timestamp, event))

    def log_send(
        self,
        from_node: str,
        to_node: str,
        message_type: str,
        params: dict,
        timestamp: int = None
    ) -> str:
        """
        Log a send_X event (same format as AG2).

        Args:
            from_node: Source node ID
            to_node: Destination node ID
            message_type: The message_type value
            params: The message parameters
            timestamp: Optional timestamp

        Returns:
            The event string that was logged
        """
        if timestamp is None:
            timestamp = self.get_timestamp()

        # Build predicate: send_{message_type}(from, to, field1, field2, ...)
        args = [f'"{from_node}"', f'"{to_node}"']

        for key in sorted(params.keys()):
            if key == "message_type":
                continue
            value = params[key]
            if isinstance(value, str):
                # Escape quotes
                escaped = value.replace('"', "'")
                args.append(f'"{escaped}"')
            elif isinstance(value, (int, float)):
                args.append(str(value))
            elif isinstance(value, list):
                # Convert list to string representation
                escaped = str(value).replace('"', "'")
                args.append(f'"{escaped}"')
            else:
                escaped = str(value).replace('"', "'")
                args.append(f'"{escaped}"')

        event = f'send_{message_type}({",".join(args)})'
        self.log(event, timestamp)
        return event

    def log_tool_call(
        self,
        agent: str,
        tool_name: str,
        params: dict,
        timestamp: int = None
    ) -> str:
        """
        Log a tool call event (same format as AG2).

        Args:
            agent: Agent/node ID calling the tool
            tool_name: Name of the tool
            params: Tool arguments
            timestamp: Optional timestamp

        Returns:
            The event string that was logged
        """
        if timestamp is None:
            timestamp = self.get_timestamp()

        # Build predicate: tool_name(agent, arg1, arg2, ...)
        args = [f'"{agent}"']

        for key in sorted(params.keys()):
            value = params[key]
            if isinstance(value, str):
                escaped = value.replace('"', "'")
                args.append(f'"{escaped}"')
            elif isinstance(value, (int, float, bool)):
                args.append(str(value))
            else:
                escaped = str(value).replace('"', "'")
                args.append(f'"{escaped}"')

        event = f'{tool_name}({",".join(args)})'
        self.log(event, timestamp)
        return event

    def get_log(self) -> str:
        """Get MFOTL formatted log string"""
        if not self.events:
            return ""

        lines = []
        for ts, event in sorted(self.events, key=lambda x: x[0]):
            lines.append(f"@{ts} {event};")

        # Add trailing timestamp
        if self.events:
            last_ts = max(ts for ts, _ in self.events)
            lines.append(f"@{last_ts + 1}")

        return "\n".join(lines)

    def get_events(self) -> list[tuple[int, str]]:
        """Get list of (timestamp, event) tuples"""
        return list(self.events)

    def clear(self):
        """Clear all events"""
        self.events = []


# ============================================================================
# FormalToolNode - Tool Execution with Policy Check
# ============================================================================

class FormalToolNode:
    """
    Wraps tool execution with:
    - MFOTL event logging
    - Policy enforcement before execution

    Similar to AG2's execute_tool() validation.
    """

    def __init__(
        self,
        tools: list[BaseTool],
        node_id: str,
        logger: MFOTLLogger,
        enforcer: EnforcerType = None,
        handle_tool_errors: bool = True,
        tools_node_name: str = None
    ):
        """
        Args:
            tools: List of LangChain tools
            node_id: Which agent/node is calling tools
            logger: MFOTLLogger instance
            enforcer: Optional policy enforcer
            handle_tool_errors: If True, return error message instead of raising
            tools_node_name: Name of this tool node (for edge tracking)
        """
        self.tools = {tool.name: tool for tool in tools}
        self.node_id = node_id
        self.logger = logger
        self.enforcer = enforcer
        self.handle_tool_errors = handle_tool_errors
        self.tools_node_name = tools_node_name or f"{node_id}_tools"

    def __call__(self, state: dict) -> dict:
        """
        Execute tool calls from the last AI message.

        Args:
            state: Graph state with 'messages' key

        Returns:
            State update with tool results
        """
        # Log tool node execution (for direct edge tracking)
        self.logger.log_node_execute(self.tools_node_name)

        messages = state.get("messages", [])
        if not messages:
            return {"messages": []}

        last_message = messages[-1]

        # Check if last message has tool calls
        if not hasattr(last_message, "tool_calls") or not last_message.tool_calls:
            return {"messages": []}

        tool_messages = []

        for tool_call in last_message.tool_calls:
            tool_name = tool_call["name"]
            tool_args = tool_call.get("args", {})
            tool_call_id = tool_call.get("id", "")

            result = self._execute_one(tool_name, tool_args, tool_call_id)
            tool_messages.append(result)

        return {"messages": tool_messages}

    def _execute_one(
        self,
        tool_name: str,
        tool_args: dict,
        tool_call_id: str
    ) -> ToolMessage:
        """Execute a single tool call with logging and policy check"""

        timestamp = self.logger.get_timestamp()

        # Check if tool exists
        if tool_name not in self.tools:
            error_msg = f"Tool '{tool_name}' not found. Available: {list(self.tools.keys())}"
            return ToolMessage(content=error_msg, tool_call_id=tool_call_id)

        # Build MFOTL event for policy check
        event = self.logger.log_tool_call(self.node_id, tool_name, tool_args, timestamp)

        # Check policy BEFORE execution
        if self.enforcer:
            if HAS_ENFORCER and isinstance(self.enforcer, PolicyEnforcer):
                result = self.enforcer.check(event, timestamp)
                if result.action == EnforcementAction.BLOCK:
                    error_msg = f"BLOCKED by policy: {result.violation_reason}"
                    print(f"[BLOCKED] {self.node_id}.{tool_name}: {result.violation_reason}")
                    return ToolMessage(content=error_msg, tool_call_id=tool_call_id)
                # Record event in enforcer history
                self.enforcer.record_event(event, timestamp)
            elif hasattr(self.enforcer, 'would_violate'):
                violates, reason = self.enforcer.would_violate(event, timestamp)
                if violates:
                    error_msg = f"BLOCKED by policy: {reason}"
                    print(f"[BLOCKED] {self.node_id}.{tool_name}: {reason}")
                    return ToolMessage(content=error_msg, tool_call_id=tool_call_id)
                self.enforcer.record_event(event, timestamp)

        # Execute tool
        try:
            tool = self.tools[tool_name]
            result = tool.invoke(tool_args)

            # Convert result to string if needed
            if not isinstance(result, str):
                result_str = json.dumps(result, default=str)
            else:
                result_str = result

            # Log tool result (captures information flow back from tool)
            result_summary = result_str[:200] if len(result_str) > 200 else result_str
            self.logger.log_tool_result(self.node_id, tool_name, result_summary, timestamp)

            return ToolMessage(content=result_str, tool_call_id=tool_call_id)

        except Exception as e:
            if self.handle_tool_errors:
                error_msg = f"Tool execution error: {str(e)}"
                # Log error as tool result too
                self.logger.log_tool_result(self.node_id, tool_name, f"ERROR: {str(e)}", timestamp)
                return ToolMessage(content=error_msg, tool_call_id=tool_call_id)
            else:
                raise


# ============================================================================
# OutputParser - Parse and Validate Node Outputs
# ============================================================================

class OutputParser:
    """
    Parses node outputs to extract structured content.

    Handles various output formats:
    - Direct dict with message_type
    - AIMessage with JSON content
    - Messages list
    """

    @staticmethod
    def parse(output: Any) -> dict | None:
        """
        Parse output to extract structured content.

        Returns:
            Parsed dict with message_type and fields, or None if not parseable
        """
        # Direct dict
        if isinstance(output, dict):
            # Check if it has message_type directly
            if "message_type" in output:
                return output

            # Check in 'messages' key
            if "messages" in output:
                messages = output["messages"]
                if messages:
                    return OutputParser._parse_message(messages[-1])

            # Check in 'content' key
            if "content" in output:
                return OutputParser._try_parse_json(output["content"])

        # AIMessage or similar
        if hasattr(output, "content"):
            return OutputParser._try_parse_json(output.content)

        return None

    @staticmethod
    def _parse_message(message: Any) -> dict | None:
        """Parse a single message"""
        if hasattr(message, "content"):
            content = message.content
            return OutputParser._try_parse_json(content)
        elif isinstance(message, dict) and "content" in message:
            return OutputParser._try_parse_json(message["content"])
        return None

    @staticmethod
    def _try_parse_json(content: Any) -> dict | None:
        """Try to parse content as JSON"""
        if not isinstance(content, str):
            if isinstance(content, dict):
                return content if "message_type" in content else None
            return None

        try:
            parsed = json.loads(content)
            if isinstance(parsed, dict):
                # Handle nested {"action": "send_info", "args": {...}} format
                if parsed.get("action") == "send_info" and "args" in parsed:
                    return parsed["args"]
                return parsed if "message_type" in parsed else None
        except json.JSONDecodeError:
            pass

        return None


# ============================================================================
# EdgeMonitor - Log and Check at Edge Transitions
# ============================================================================

class EdgeMonitor:
    """
    Monitors edge transitions to:
    - Log send_X events (output from source → destination)
    - Check policy before allowing transition

    The "to" node is determined by the graph edge, not by the agent.
    """

    def __init__(
        self,
        logger: MFOTLLogger,
        enforcer: EnforcerType = None,
        specs: dict[str, NodeSpec] = None
    ):
        """
        Args:
            logger: MFOTLLogger instance
            enforcer: Optional policy enforcer
            specs: Dict of node_id -> NodeSpec for schema info
        """
        self.logger = logger
        self.enforcer = enforcer
        self.specs = specs or {}
        self._pending_output: dict = {}  # Store output for edge logging

    def capture_output(self, node_id: str, output: dict, timestamp: int = None):
        """
        Capture node output for logging at the next edge.

        Called after node executes, before edge transition.
        """
        if timestamp is None:
            timestamp = self.logger.get_timestamp()

        self._pending_output[node_id] = {
            "output": output,
            "timestamp": timestamp
        }

    def log_edge(
        self,
        from_node: str,
        to_node: str,
        output: dict = None
    ) -> tuple[bool, str]:
        """
        Log edge transition as send_X event.

        Args:
            from_node: Source node ID
            to_node: Destination node ID
            output: Node output (or use captured pending output)

        Returns:
            (allowed, reason) - False if policy blocks
        """
        # Get output from pending if not provided
        if output is None and from_node in self._pending_output:
            pending = self._pending_output.pop(from_node)
            output = pending["output"]
            timestamp = pending["timestamp"]
        else:
            timestamp = self.logger.get_timestamp()

        if output is None:
            # Still log the edge transition even without output
            self.logger.log_edge_transition(from_node, to_node, timestamp)
            return True, ""

        # Parse output to get message_type and params
        parsed = OutputParser.parse(output)

        if not parsed or "message_type" not in parsed:
            # Log edge transition for non-structured outputs
            self.logger.log_edge_transition(from_node, to_node, timestamp)
            return True, ""  # Not a structured output, but still logged

        message_type = parsed["message_type"]

        # Log the send_X event
        event = self.logger.log_send(
            from_node=from_node,
            to_node=to_node,
            message_type=message_type,
            params=parsed,
            timestamp=timestamp
        )

        # Check policy
        if self.enforcer:
            if HAS_ENFORCER and isinstance(self.enforcer, PolicyEnforcer):
                result = self.enforcer.check(event, timestamp)
                if result.action == EnforcementAction.BLOCK:
                    print(f"[BLOCKED] {from_node} → {to_node}: {result.violation_reason}")
                    return False, result.violation_reason
                self.enforcer.record_event(event, timestamp)
            elif hasattr(self.enforcer, 'would_violate'):
                violates, reason = self.enforcer.would_violate(event, timestamp)
                if violates:
                    print(f"[BLOCKED] {from_node} → {to_node}: {reason}")
                    return False, reason
                self.enforcer.record_event(event, timestamp)

        return True, ""

    def wrap_conditional_edge(
        self,
        edge_func: Callable,
        from_node: str
    ) -> Callable:
        """
        Wrap a conditional edge function to log transitions.

        Args:
            edge_func: Original routing function (state) -> next_node
            from_node: Source node ID

        Returns:
            Wrapped function that logs before returning
        """
        @wraps(edge_func)
        def wrapped(state: dict) -> str:
            # Get destination from original function
            to_node = edge_func(state)

            # Get the output that should have been captured
            if from_node in self._pending_output:
                output = self._pending_output[from_node]["output"]
            else:
                # Try to get from state
                output = state

            # Log the edge transition
            allowed, reason = self.log_edge(from_node, to_node, output)

            if not allowed:
                # Policy blocked - could raise or return special node
                # For now, we'll still return the destination but log the block
                pass

            return to_node

        return wrapped


# ============================================================================
# FormalNode - Wrapper for Node Functions
# ============================================================================

class FormalNode:
    """
    Wraps a LangGraph node function with:
    - Node execution logging
    - Output schema validation (with retry loop)
    - Output capture for edge logging

    Validates LLM output against NodeSpec schemas and retries with feedback if invalid.
    """

    def __init__(
        self,
        node_func: Callable,
        spec: NodeSpec,
        edge_monitor: EdgeMonitor,
        logger: "MFOTLLogger" = None,
        model: BaseChatModel = None,
        max_retries: int = 3
    ):
        """
        Args:
            node_func: Original node function
            spec: NodeSpec with output schemas
            edge_monitor: EdgeMonitor for capturing output
            logger: MFOTLLogger for node execution logging
            model: LLM for retry loop (validation feedback)
            max_retries: Max validation retries
        """
        self.node_func = node_func
        self.spec = spec
        self.edge_monitor = edge_monitor
        self.logger = logger
        self.model = model
        self.max_retries = max_retries

    def _extract_content(self, output: dict) -> str | None:
        """Extract content string from node output."""
        if not isinstance(output, dict):
            return None

        messages = output.get("messages", [])
        if not messages:
            return None

        last_msg = messages[-1]

        # Handle AIMessage or similar
        if hasattr(last_msg, 'content'):
            return last_msg.content
        elif isinstance(last_msg, dict) and 'content' in last_msg:
            return last_msg['content']

        return None

    def _parse_and_validate(self, content: str) -> tuple[bool, dict | None, str]:
        """
        Parse JSON and validate against schema.

        Returns:
            (is_valid, parsed_dict, error_message)
        """
        if not content or not isinstance(content, str):
            return True, None, ""  # No content to validate

        # Skip if no schemas defined
        if not self.spec.output_schemas:
            return True, None, ""

        # Try to parse JSON
        try:
            parsed = json.loads(content)
        except json.JSONDecodeError as e:
            return False, None, f"Invalid JSON: {str(e)}"

        if not isinstance(parsed, dict):
            return False, None, "Output must be a JSON object"

        # Check for message_type
        message_type = parsed.get("message_type")
        if not message_type:
            # No message_type - might be a tool call or other response
            # Check if it has tool_calls (then it's valid)
            if "tool_calls" in str(content) or not self.spec.output_schemas:
                return True, parsed, ""
            return False, parsed, f"Missing 'message_type'. Valid types: {list(self.spec.output_schemas.keys())}"

        # Validate against schema
        is_valid, error = self.spec.validate_output(parsed)
        return is_valid, parsed, error

    def _build_feedback_message(self, error: str, original_content: str) -> str:
        """Build feedback message for LLM retry."""
        schemas_info = []
        for name, schema in self.spec.output_schemas.items():
            params = schema.get("params", schema.get("required_fields", {}))
            param_list = []
            for pname, pspec in params.items():
                ptype = pspec.get("type", "str") if isinstance(pspec, dict) else pspec
                param_list.append(f"  - {pname}: {ptype}")
            schemas_info.append(f"'{name}':\n" + "\n".join(param_list))

        return f"""Your previous response had an error:

ERROR: {error}

Your response was:
{original_content[:500]}

Please fix the error and respond with valid JSON. Available message types:
{chr(10).join(schemas_info)}

Respond with ONLY the corrected JSON, no explanation."""

    def __call__(self, state: dict) -> dict:
        """Execute node with validation and output capture"""

        # Log node execution start
        if self.logger:
            self.logger.log_node_execute(self.spec.node_id)

            # Log any tool messages being received
            messages = state.get("messages", [])
            for msg in messages:
                if hasattr(msg, '__class__') and msg.__class__.__name__ == 'ToolMessage':
                    tool_call_id = getattr(msg, 'tool_call_id', '')
                    self.logger.log_message_received(
                        self.spec.node_id,
                        "ToolMessage",
                        tool_call_id[:50] if tool_call_id else ""
                    )
                    break

        # Execute node
        output = self.node_func(state)

        # Validate and retry if needed
        if self.model and self.spec.output_schemas:
            output = self._validate_with_retry(state, output)

        # Log state writes
        if self.logger and isinstance(output, dict):
            for key, value in output.items():
                if key != "messages" and value is not None:
                    value_summary = str(value)[:100] if value else ""
                    self.logger.log_state_write(self.spec.node_id, key, value_summary)

        # Capture output for edge logging
        self.edge_monitor.capture_output(
            self.spec.node_id,
            output
        )

        return output

    def _validate_with_retry(self, state: dict, output: dict) -> dict:
        """Validate output and retry with feedback if invalid."""
        from langchain_core.messages import HumanMessage, AIMessage, SystemMessage

        content = self._extract_content(output)

        # Skip validation for tool calls
        if content and hasattr(output.get("messages", [None])[-1], 'tool_calls'):
            last_msg = output["messages"][-1]
            if hasattr(last_msg, 'tool_calls') and last_msg.tool_calls:
                return output  # Tool call, no validation needed

        is_valid, parsed, error = self._parse_and_validate(content)

        if is_valid:
            return output

        # Retry loop
        current_output = output
        for attempt in range(1, self.max_retries + 1):
            print(f"[{self.spec.node_id}] Validation failed (attempt {attempt}/{self.max_retries}): {error}")

            # Build feedback
            feedback = self._build_feedback_message(error, content or "")

            # Get messages from state and add feedback
            messages = list(state.get("messages", []))

            # Add the failed response and feedback
            if content:
                messages.append(AIMessage(content=content))
            messages.append(HumanMessage(content=feedback))

            # Retry with LLM
            try:
                response = self.model.invoke(messages)
                new_content = response.content if hasattr(response, 'content') else str(response)

                # Validate new response
                is_valid, parsed, error = self._parse_and_validate(new_content)

                if is_valid:
                    print(f"[{self.spec.node_id}] ✓ Validation passed after {attempt} retry(ies)")
                    # Update output with corrected response
                    current_output = {
                        **output,
                        "messages": [response]
                    }
                    return current_output

                content = new_content

            except Exception as e:
                print(f"[{self.spec.node_id}] Retry error: {e}")
                error = str(e)

        print(f"[{self.spec.node_id}] ✗ Validation failed after {self.max_retries} retries, using last output")
        return current_output


# ============================================================================
# FormalStateGraph - Builder Helper
# ============================================================================

class FormalStateGraph:
    """
    Helper to build a LangGraph StateGraph with formal verification.

    Usage:
        config = yaml.safe_load(open("hospitalgpt.yaml"))
        enforcer = PolicyEnforcer(...)

        formal = FormalStateGraph(config, enforcer)

        formal.add_node("supervisor", supervisor_func)
        formal.add_node("data_analyst", analyst_func)
        formal.add_tools("data_analyst", [get_patients_tool])

        formal.add_edge(START, "supervisor")
        formal.add_conditional_edges("supervisor", route_func, {...})

        graph = formal.compile()

        # After running
        print(formal.get_mfotl_log())
    """

    def __init__(
        self,
        config: dict = None,
        enforcer: EnforcerType = None,
        state_schema: type = None,
        verbose: bool = False
    ):
        """
        Args:
            config: YAML config dict (same format as AG2)
            enforcer: Policy enforcer instance
            state_schema: State TypedDict class (or uses default)
            verbose: If True, log low-level events (node_execute, state_write, etc.)
                     If False (default), only log business events (send_X, tool calls)
        """
        self.config = config or {}
        self.enforcer = enforcer
        self.verbose = verbose

        # Create logger and edge monitor
        self.logger = MFOTLLogger(verbose=verbose)

        # Load specs from config
        self.specs: dict[str, NodeSpec] = {}
        if config and "agents" in config:
            for node_id in config["agents"].keys():
                self.specs[node_id] = NodeSpec.from_yaml_config(node_id, config)

        self.edge_monitor = EdgeMonitor(
            logger=self.logger,
            enforcer=enforcer,
            specs=self.specs
        )

        # Create underlying StateGraph
        if state_schema:
            self.graph = StateGraph(state_schema)
        else:
            # Use default state with messages
            from typing import Annotated, TypedDict
            from langgraph.graph.message import add_messages

            class DefaultState(TypedDict):
                messages: Annotated[list, add_messages]

            self.graph = StateGraph(DefaultState)

        # Track nodes and tools for reference
        self._nodes: dict[str, Callable] = {}
        self._tool_nodes: dict[str, FormalToolNode] = {}
        # Track direct edges for logging (from_node -> to_node)
        self._direct_edges: list[tuple[str, str]] = []

    def add_node(
        self,
        node_id: str,
        node_func: Callable,
        model: BaseChatModel = None,
        max_retries: int = 3
    ):
        """
        Add a node with formal verification wrapper.

        Args:
            node_id: Node identifier (must match config)
            node_func: Node function (state) -> state_update
            model: LLM for retry loop (optional)
            max_retries: Max validation retries
        """
        # Get spec from config (or create minimal one)
        spec = self.specs.get(node_id)
        if not spec:
            spec = NodeSpec(
                node_id=node_id,
                description=f"Node {node_id}",
                output_schemas={},
                tools={}
            )
            self.specs[node_id] = spec

        # Wrap with FormalNode
        formal_node = FormalNode(
            node_func=node_func,
            spec=spec,
            edge_monitor=self.edge_monitor,
            logger=self.logger,
            model=model,
            max_retries=max_retries
        )

        self._nodes[node_id] = formal_node
        self.graph.add_node(node_id, formal_node)

    def add_tools(
        self,
        node_id: str,
        tools: list[BaseTool],
        tools_node_name: str = None
    ):
        """
        Add a FormalToolNode for a specific agent.

        Args:
            node_id: Agent/node that owns these tools
            tools: List of LangChain tools
            tools_node_name: Name for the tools node (default: {node_id}_tools)
        """
        if tools_node_name is None:
            tools_node_name = f"{node_id}_tools"

        tool_node = FormalToolNode(
            tools=tools,
            node_id=node_id,
            logger=self.logger,
            enforcer=self.enforcer,
            tools_node_name=tools_node_name
        )

        self._tool_nodes[tools_node_name] = tool_node
        self.graph.add_node(tools_node_name, tool_node)

        # Update specs with tool information (for generator extraction)
        if node_id in self.specs:
            for tool in tools:
                tool_name = getattr(tool, 'name', tool.__name__ if hasattr(tool, '__name__') else str(tool))
                tool_desc = getattr(tool, 'description', '')
                if not tool_desc and hasattr(tool, '__doc__') and tool.__doc__:
                    tool_desc = tool.__doc__.strip().split('\n')[0]

                # Extract params from tool
                params = {}
                if hasattr(tool, 'args_schema') and tool.args_schema:
                    schema = tool.args_schema
                    if hasattr(schema, 'model_fields'):
                        for field_name, field_info in schema.model_fields.items():
                            annotation = field_info.annotation
                            type_name = self._get_type_name(annotation)
                            params[field_name] = {"type": type_name}

                self.specs[node_id].tools[tool_name] = {
                    "type": "tool",
                    "description": tool_desc,
                    "params": params
                }

    def _get_type_name(self, annotation) -> str:
        """Convert Python type annotation to simple type name"""
        if annotation is None:
            return "str"
        type_str = str(annotation).lower()
        if 'int' in type_str:
            return "int"
        elif 'float' in type_str:
            return "float"
        elif 'bool' in type_str:
            return "bool"
        elif 'list' in type_str:
            return "list"
        elif 'dict' in type_str:
            return "dict"
        else:
            return "str"

    def add_edge(self, from_node: str, to_node: str):
        """Add a direct edge with transition logging"""
        # Track this as a direct edge for logging
        self._direct_edges.append((from_node, to_node))
        self.logger._direct_edges.add((from_node, to_node))
        self.graph.add_edge(from_node, to_node)

    def add_conditional_edges(
        self,
        from_node: str,
        route_func: Callable,
        path_map: dict[str, str] = None
    ):
        """
        Add conditional edges with logging.

        Args:
            from_node: Source node
            route_func: Routing function (state) -> next_node
            path_map: Optional mapping of return values to node names
        """
        # Wrap routing function with edge monitor
        wrapped_func = self.edge_monitor.wrap_conditional_edge(
            route_func,
            from_node
        )

        if path_map:
            self.graph.add_conditional_edges(from_node, wrapped_func, path_map)
        else:
            self.graph.add_conditional_edges(from_node, wrapped_func)

    def set_entry_point(self, node_id: str):
        """Set the entry point node"""
        self.graph.add_edge(START, node_id)

    def set_finish_point(self, node_id: str):
        """Set a finish point (edge to END)"""
        self.graph.add_edge(node_id, END)

    def compile(self, **kwargs) -> CompiledStateGraph:
        """Compile the graph"""
        return self.graph.compile(**kwargs)

    def get_logger(self) -> MFOTLLogger:
        """Get the MFOTL logger"""
        return self.logger

    def get_mfotl_log(self) -> str:
        """Get the MFOTL log as string"""
        return self.logger.get_log()

    def get_events(self) -> list[tuple[int, str]]:
        """Get list of (timestamp, event) tuples"""
        return self.logger.get_events()

    def get_schema_prompt(self, node_id: str) -> str:
        """
        Get the schema prompt for a specific node.

        This can be injected into the LLM system prompt to enforce output format.

        Args:
            node_id: The node ID

        Returns:
            Schema prompt string, or empty string if no schema defined
        """
        if node_id not in self.specs:
            return ""
        return self.specs[node_id].get_schema_prompt()

    def get_node_spec(self, node_id: str) -> NodeSpec | None:
        """Get the NodeSpec for a node"""
        return self.specs.get(node_id)


# ============================================================================
# Node Factory: Create Node Functions from YAML Schema
# ============================================================================

def create_schema_enforced_node(
    node_id: str,
    spec: NodeSpec,
    model: BaseChatModel,
    base_prompt: str = "",
    tools: list = None
) -> Callable:
    """
    Create a node function that enforces output schema from YAML.

    The schema prompt is automatically generated from NodeSpec and
    appended to the base_prompt.

    Args:
        node_id: Node identifier
        spec: NodeSpec with output_schemas
        model: LangChain chat model
        base_prompt: Base system prompt describing the node's role
        tools: Optional list of tools to bind

    Returns:
        Node function (state) -> state_update
    """
    from langchain_core.messages import SystemMessage

    # Generate schema prompt from spec
    schema_prompt = spec.get_schema_prompt()

    # Build full system prompt
    full_prompt = base_prompt
    if schema_prompt:
        full_prompt = f"{base_prompt}\n\n{schema_prompt}"

    # Bind tools if provided
    if tools:
        model_with_tools = model.bind_tools(tools)
    else:
        model_with_tools = model

    def node_func(state: dict) -> dict:
        messages = [SystemMessage(content=full_prompt)] + list(state.get("messages", []))
        response = model_with_tools.invoke(messages)
        return {"messages": [response], "current_agent": node_id}

    return node_func


# ============================================================================
# Convenience Function: Create Formal Agent Graph
# ============================================================================

def create_formal_graph(
    config: dict,
    enforcer: EnforcerType = None,
    state_schema: type = None
) -> FormalStateGraph:
    """
    Create a FormalStateGraph from config.

    Convenience function that creates the builder.

    Args:
        config: YAML config dict
        enforcer: Optional policy enforcer
        state_schema: Optional state TypedDict

    Returns:
        FormalStateGraph builder
    """
    return FormalStateGraph(
        config=config,
        enforcer=enforcer,
        state_schema=state_schema
    )
