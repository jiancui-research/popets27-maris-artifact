"""
FormalAgent - Agent with built-in reference monitor and action generation

Architecture (CORRECTED):
┌─────────────────────────────────────────────┐
│  FormalAgent                                │
│  ┌─────────────────────────────────────┐   │
│  │ LLM (Structured Output)             │   │
│  │ - Outputs predefined actions only   │   │
│  │ - Format checker validates          │   │
│  │ - Iterative feedback if incorrect   │   │
│  └─────────────────┬───────────────────┘   │
│                    ▼                        │
│  ┌─────────────────────────────────────┐   │
│  │ Action Execution Request            │   │
│  │ (tool call, message send)           │   │
│  └─────────────────┬───────────────────┘   │
│                    ▼                        │
│  ┌─────────────────────────────────────┐   │
│  │ Built-in Reference Monitor          │   │
│  │ 1. Capture action                   │   │
│  │ 2. Check policy (FIRST!)            │   │
│  │ 3. Transform to MFOTL               │   │
│  │ 4. Append to log (only if allowed)  │   │
│  └─────────────────┬───────────────────┘   │
│                    ▼                        │
│  ┌─────────────────────────────────────┐   │
│  │ If Allowed: Execute Actual Action   │   │
│  │ (run tool, send message)            │   │
│  └─────────────────────────────────────┘   │
└─────────────────────────────────────────────┘

CRITICAL: Policy check happens BEFORE action execution and logging!
"""

from typing import Any, Callable, Optional
from dataclasses import dataclass, field
from .action import Action, SendInfoAction, ToolCallAction
from .llm_client import LLMClient
import json
import time


@dataclass
class AgentSpec:
    """
    Agent specification with capabilities

    allowed_actions can be:
    - set[str]: Simple list of action names (backward compatible)
    - dict: Detailed action specs with field-level permissions and type checking
      Example:
      {
        "send_info": {
          "to_agents": ["supervisor"],
          "message_schemas": {...}
        },
        "get_patients": {
          "type": "tool",
          "params": {"min_age": int, "max_age": int}
        }
      }
    """
    agent_id: str
    description: str
    allowed_actions: dict | set[str] = field(default_factory=dict)
    predefined_actions: list[str] = field(default_factory=list)  # List of allowed actions

    def get_action_names(self) -> set[str]:
        """Get set of allowed action names"""
        if isinstance(self.allowed_actions, set):
            return self.allowed_actions
        elif isinstance(self.allowed_actions, dict):
            return set(self.allowed_actions.keys())
        else:
            return set()

    def get_action_spec(self, action_name: str) -> dict | None:
        """Get detailed spec for an action"""
        if isinstance(self.allowed_actions, dict):
            return self.allowed_actions.get(action_name)
        return None


@dataclass
class Message:
    """Agent message"""
    content: str | dict
    sender: str
    role: str = "user"  # "user" or "assistant"


@dataclass
class ChatResult:
    """Result of a chat conversation"""
    chat_history: list[Message]
    summary: str = ""
    cost: dict = field(default_factory=dict)
    human_input: list = field(default_factory=list)


# ============================================================================
# Format Checker - Validates LLM structured output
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

        # Check if 'action' field exists
        if "action" not in llm_output:
            return False, "Output must contain 'action' field. Example: {\"action\": \"send_info\", \"args\": {...}}"

        action_name = llm_output["action"]

        # Check if action is allowed
        if action_name not in self.allowed_actions:
            allowed_list = ", ".join(sorted(self.allowed_actions))
            return False, f"Action '{action_name}' not allowed. Must be one of: {allowed_list}"

        # Check if 'args' field exists
        if "args" not in llm_output:
            return False, f"Output must contain 'args' field for action '{action_name}'"

        # Valid!
        return True, "Valid action format"

    def iterative_feedback(self, llm_output: dict, max_retries: int = 3) -> tuple[bool, dict, list[str]]:
        """
        Validate with iterative feedback loop.

        Args:
            llm_output: Initial LLM output
            max_retries: Max retry attempts

        Returns:
            (success, validated_output, feedback_history) tuple
        """
        feedback_history = []
        current_output = llm_output

        for attempt in range(max_retries):
            is_valid, feedback = self.validate(current_output)
            feedback_history.append(f"Attempt {attempt+1}: {feedback}")

            if is_valid:
                return True, current_output, feedback_history

            # In real implementation, would call LLM again with feedback
            # For now, just return failure
            # TODO: Add LLM call with feedback

        return False, current_output, feedback_history


# ============================================================================
# Built-in Reference Monitor
# ============================================================================

class BuiltInReferenceMonitor:
    """
    Reference monitor integrated into FormalAgent.
    Captures actions, transforms to MFOTL, logs, and checks policy.

    Supports:
    - Action name validation
    - Field-level access control (for send_info)
    - Argument type checking (for tool calls)
    - MFOTL logging
    """

    def __init__(self, spec: 'AgentSpec'):
        """
        Args:
            spec: AgentSpec with allowed_actions (dict or set)
        """
        self.spec = spec
        self.allowed_events = spec.get_action_names()
        self.event_buffer: list[tuple[int, str]] = []  # (timestamp, mfotl_event)
        self.blocked_events: list[tuple[int, str, str]] = []  # (timestamp, event, reason)
        self.current_timestamp = 1000

    def capture_and_log(self, action: Action) -> bool:
        """
        Capture action, CHECK POLICY, then log and execute if allowed.

        Flow:
        1. Capture action
        2. Check if event type is allowed
        3. Transform to MFOTL
        4. Check policy (temporal logic check)
        5. Only if all checks pass: Append to log
        6. Return allowed/blocked

        Args:
            action: Action to process

        Returns:
            True if allowed, False if blocked
        """
        # Step 1: Capture action
        action_type = action.action_type

        # Step 2: Check if event type is allowed
        if action_type not in self.allowed_events:
            reason = f"Event '{action_type}' not in allowed events"
            self.blocked_events.append((action.timestamp, action_type, reason))
            return False

        # Step 2.5: Field-level validation for send_info
        if isinstance(action, SendInfoAction):
            valid, error_msg = self.validate_send_info_fields(action)
            if not valid:
                reason = f"Field-level validation failed: {error_msg}"
                self.blocked_events.append((action.timestamp, action_type, reason))
                return False

        # Step 2.6: Argument type validation for tool calls
        if isinstance(action, ToolCallAction):
            valid, error_msg = self.validate_argument_types(action)
            if not valid:
                reason = f"Type validation failed: {error_msg}"
                self.blocked_events.append((action.timestamp, action_type, reason))
                return False

        # Step 3: Transform to MFOTL (returns list of events)
        mfotl_events = action.to_mfotl()

        # Step 4: Check policy (temporal logic check)
        # TODO: Add actual policy checking with MFOTL formulas
        # For now, just allow all (but structure is ready for policy checking)
        policy_check_passed = True

        if not policy_check_passed:
            reason = f"Policy check failed for event '{action_type}'"
            self.blocked_events.append((action.timestamp, action_type, reason))
            return False

        # Step 5: Only if all checks passed - Append all events to log
        for mfotl_event in mfotl_events:
            self.event_buffer.append((action.timestamp, mfotl_event))

        return True

    def validate_send_info_fields(self, action: 'SendInfoAction') -> tuple[bool, str]:
        """
        Validate send_info action against field-level permissions

        Checks:
        - to_agent is in allowed to_agents list
        - Only allowed_fields are sent
        - No blocked_fields are sent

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

        # Check fields in message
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

    def validate_argument_types(self, action: 'ToolCallAction') -> tuple[bool, str]:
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
        if not action_spec or 'args' not in action_spec:
            return True, ""  # No spec = no type checking

        arg_specs = action_spec['args']
        provided_args = action.args

        # Check each argument specification
        for arg_name, arg_spec in arg_specs.items():
            # Handle both simple (type) and complex (dict with type/required/range) specs
            if isinstance(arg_spec, dict):
                arg_type = arg_spec.get('type')
                required = arg_spec.get('required', False)
                arg_range = arg_spec.get('range')
            else:
                arg_type = arg_spec
                required = False
                arg_range = None

            # Check required
            if required and arg_name not in provided_args:
                return False, f"Missing required argument: '{arg_name}'"

            # Check type if argument provided
            if arg_name in provided_args:
                value = provided_args[arg_name]

                # Type checking
                if arg_type == int and not isinstance(value, int):
                    return False, f"Argument '{arg_name}' must be int, got {type(value).__name__}"
                elif arg_type == str and not isinstance(value, str):
                    return False, f"Argument '{arg_name}' must be str, got {type(value).__name__}"
                elif arg_type == list and not isinstance(value, list):
                    return False, f"Argument '{arg_name}' must be list, got {type(value).__name__}"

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
# FormalAgent - Main Agent Class
# ============================================================================

class FormalAgent:
    """
    Formal agent with built-in reference monitor and action generation.

    Key features:
    - Built-in reference monitor (captures, logs, checks all actions)
    - LLM action generation (structured output only)
    - Format checker with iterative feedback
    - Tool registration and execution
    - Message exchange with other agents
    """

    def __init__(
        self,
        spec: AgentSpec,
        llm_config: Optional[dict[str, Any] | LLMClient | bool] = None
    ):
        """
        Args:
            spec: Agent specification (includes allowed_actions)
            llm_config: LLM configuration - can be:
                - dict: LLM configuration (model, api_key, etc.) - creates OpenAILLMClient
                - LLMClient: Pre-configured LLM client instance
                - False or None: Disable LLM (use rule-based logic)
        """
        self.spec = spec
        self.agent_id = spec.agent_id
        self.allowed_actions = spec.get_action_names()  # Get set of action names
        self.predefined_actions = spec.predefined_actions

        # Built-in reference monitor - uses full spec for detailed validation
        self.monitor = BuiltInReferenceMonitor(spec)

        # Format checker
        self.format_checker = FormatChecker(list(self.allowed_actions))

        # Tool map
        self._tool_map: dict[str, dict] = {}

        # Chat history (for LLM)
        self.chat_messages: dict[str, list[Message]] = {}

        # Action history
        self.action_history: list[Action] = []

        # Timestamp counter
        self._timestamp = 1000

        # Global policy manager (optional - set by manager.register_agent())
        self._global_policy_manager: Optional['GlobalPolicyManager'] = None

        # Worker agents (for master/supervisor agents doing dynamic routing)
        self._worker_agents: dict[str, 'FormalAgent'] = {}

        # LLM client setup
        self.llm_config = llm_config
        self.client = self._create_llm_client(llm_config)

        # System message for LLM (created after _worker_agents initialized)
        self.system_message = self._create_system_message()

    def _create_llm_client(self, llm_config: Optional[dict | LLMClient | bool]) -> Optional[LLMClient]:
        """Create LLM client from config"""
        if llm_config is False or llm_config is None:
            # No LLM - use rule-based logic
            return None

        if isinstance(llm_config, dict):
            # Create OpenAI client from config
            from .llm_client import OpenAILLMClient
            return OpenAILLMClient(**llm_config)

        # Already a client instance
        return llm_config

    def _create_system_message(self) -> str:
        """Create system message for LLM with action constraints"""
        allowed_actions_str = ", ".join(sorted(self.allowed_actions))

        base_message = f"""You are: {self.spec.description}
Agent ID: {self.agent_id}

You can only perform predefined actions from your allowed action set.

You MUST respond with a JSON object in this exact format:
{{
  "action": "<action_name>",
  "args": {{<arguments>}}
}}

Allowed actions: {allowed_actions_str}

You can ONLY use actions from the allowed list above.
Do not use natural language responses - only JSON with predefined actions.

Examples:
- {{"action": "send_info", "args": {{"to": "agent2", "message": "Hello"}}}}
- {{"action": "query", "args": {{"condition": "diabetes", "min_age": 50}}}}
"""

        # Add worker agent information if this is a master/supervisor agent
        if self._worker_agents:
            workers_info = self.get_available_workers()
            workers_list = []
            for agent_id, info in workers_info.items():
                tools_str = ", ".join(info['tools']) if info['tools'] else "none"
                workers_list.append(
                    f"  - {agent_id}: {info['description']}\n    Tools: {tools_str}"
                )

            workers_section = "\n".join(workers_list)
            base_message += f"""

AVAILABLE WORKER AGENTS:
You can delegate tasks to these agents using send_info(to="agent_id", message="..."):

{workers_section}

When delegating, choose the appropriate agent based on:
- What tools they have available
- What their role/description indicates they can do

For send_info, the "to" field should be one of the agent IDs listed above.

TASK COMPLETION:
When ALL steps of the task are complete, use task_complete to signal you're done:
{{"action": "task_complete", "args": {{"summary": "Brief summary of what was accomplished"}}}}

Do NOT keep delegating after the task is complete. Use task_complete to stop.
"""

        return base_message

    # ===== Core Execution with Built-in Monitor =====

    def can_perform(self, action_type: str) -> bool:
        """Check if agent can perform action type"""
        return action_type in self.allowed_actions

    def execute_action(self, action: Action) -> bool:
        """
        Execute action through built-in reference monitor.

        Flow:
        1. Monitor captures action
        2. Monitor checks policy (temporal logic)
        3. If allowed: Monitor logs to MFOTL
        4. If allowed: Add to action history
        5. If global manager exists: Report action to it
        6. Return allowed/blocked

        IMPORTANT: Actual tool execution happens AFTER this check passes!

        Args:
            action: Action to check

        Returns:
            True if allowed (safe to execute), False if blocked
        """
        # Reference monitor: capture → check policy → log if allowed
        allowed = self.monitor.capture_and_log(action)

        if allowed:
            self.action_history.append(action)

        # Report to global policy manager if registered
        if self._global_policy_manager is not None:
            self._global_policy_manager.log_action(self.agent_id, action, allowed)

        return allowed

    # ===== LLM Behavior Generation =====

    def generate_action(
        self,
        messages: Optional[list[Message]] = None,
        sender: Optional['FormalAgent'] = None,
        max_retries: int = 3
    ) -> tuple[bool, Optional[dict]]:
        """
        Generate action using LLM with structured output.
        Uses format checker with iterative feedback (AG2-style).

        Args:
            messages: Message history (if None, uses self.chat_messages[sender])
            sender: Sender agent
            max_retries: Max retry attempts for format checking

        Returns:
            (success, action_dict) tuple:
            - success: True if valid action generated
            - action_dict: Validated action or None
        """
        if not self.client:
            return False, None

        # Get messages
        if messages is None and sender:
            messages = self.chat_messages.get(sender.agent_id, [])

        if not messages:
            return False, None

        # Convert Message objects to dict format for LLM
        llm_messages = [
            {"role": "system", "content": self.system_message}
        ]

        for msg in messages:
            llm_messages.append({
                "role": msg.role,
                "content": msg.content if isinstance(msg.content, str) else json.dumps(msg.content)
            })

        # Iterative feedback loop
        feedback_history = []

        for attempt in range(max_retries):
            try:
                # Call LLM with JSON response format
                response = self.client.create(
                    messages=llm_messages,
                    response_format={"type": "json_object"}
                )

                # Extract content
                content = response.get("content", "")

                # Parse JSON
                try:
                    action_dict = json.loads(content)
                except json.JSONDecodeError as e:
                    feedback = f"Invalid JSON: {e}. Please return valid JSON object."
                    feedback_history.append(f"Attempt {attempt+1}: {feedback}")

                    # Add feedback to messages for retry
                    llm_messages.append({"role": "assistant", "content": content})
                    llm_messages.append({"role": "user", "content": feedback})
                    continue

                # Validate with format checker
                is_valid, validation_feedback = self.format_checker.validate(action_dict)

                if is_valid:
                    # Success!
                    return True, action_dict

                # Invalid - add feedback and retry
                feedback_history.append(f"Attempt {attempt+1}: {validation_feedback}")
                llm_messages.append({"role": "assistant", "content": content})
                llm_messages.append({"role": "user", "content": validation_feedback})

            except Exception as e:
                feedback_history.append(f"Attempt {attempt+1}: Error - {e}")
                return False, None

        # All retries failed
        print(f"[{self.agent_id}] LLM failed to generate valid action after {max_retries} attempts:")
        for feedback in feedback_history:
            print(f"  {feedback}")

        return False, None

    # ===== Tool Management =====

    def register_tool(self, name: str, func: Callable, schema: dict | None = None):
        """
        Register tool for execution.

        Args:
            name: Tool name
            func: Callable function
            schema: Tool schema (optional)
        """
        self._tool_map[name] = {
            "func": func,
            "schema": schema or {}
        }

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

        # Create tool call action
        action = ToolCallAction(
            agent_id=self.agent_id,
            tool_name=tool_name,
            args=args,
            timestamp=self.get_timestamp()
        )

        # Execute through built-in monitor
        allowed = self.execute_action(action)

        if allowed:
            # Actually execute tool
            tool = self._tool_map[tool_name]
            result = tool["func"](**args)
            return result
        else:
            raise PermissionError(f"Tool call {tool_name} blocked by policy")

    # ===== Worker Agent Registry (for dynamic routing) =====

    def register_worker_agents(self, agents: list['FormalAgent']):
        """
        Register worker agents for dynamic routing.
        Used by master/supervisor agents to know which agents are available.

        Args:
            agents: List of worker agents to register
        """
        for agent in agents:
            self._worker_agents[agent.agent_id] = agent

        # Update system message to include worker information
        self.system_message = self._create_system_message()

    def get_worker_agent(self, agent_id: str) -> Optional['FormalAgent']:
        """
        Get worker agent by ID.

        Args:
            agent_id: Agent ID

        Returns:
            Worker agent or None if not found
        """
        return self._worker_agents.get(agent_id)

    def get_available_workers(self) -> dict[str, dict]:
        """
        Get information about available worker agents.

        Returns:
            Dict mapping agent_id to agent info (capabilities, tools)
        """
        workers_info = {}
        for agent_id, agent in self._worker_agents.items():
            workers_info[agent_id] = {
                "agent_id": agent_id,
                "description": agent.spec.description,
                "allowed_actions": list(agent.allowed_actions),
                "tools": list(agent._tool_map.keys())
            }
        return workers_info

    def execute_task(
        self,
        task: str,
        max_steps: int = 10,
        verbose: bool = True
    ) -> dict:
        """
        Execute a task by orchestrating worker agents automatically.
        Master agent analyzes task and delegates to workers until complete.

        Args:
            task: Task description to accomplish
            max_steps: Maximum delegation steps
            verbose: Print progress

        Returns:
            Dict with results, steps taken, and final status
        """
        if not self._worker_agents:
            raise ValueError("No worker agents registered. Call register_worker_agents() first.")

        if verbose:
            print(f"\n{'='*70}")
            print(f"[{self.agent_id}] Executing task: {task}")
            print(f"{'='*70}\n")

        # Initialize execution context
        context = {
            "task": task,
            "steps": [],
            "completed": False
        }

        # Create internal conversation history for task execution
        task_history = [
            Message(content=task, sender="system", role="user")
        ]

        for step in range(max_steps):
            if verbose:
                print(f"[Step {step+1}/{max_steps}] Master agent analyzing...")

            # Get LLM decision on next action
            # Store under "user" key since generate_reply expects that when sender=None
            self.chat_messages["user"] = task_history
            reply = self.generate_reply(sender=None)

            if reply is None:
                if verbose:
                    print("  → No action generated, stopping")
                break

            # Check if task is complete
            if isinstance(reply, dict) and reply.get('action') == 'task_complete':
                if verbose:
                    print(f"  → Task marked as complete\n")

                # Create and execute TaskCompleteAction to log it
                from .action import TaskCompleteAction
                summary = reply.get('args', {}).get('summary', 'Task completed')
                action = TaskCompleteAction(
                    agent_id=self.agent_id,
                    timestamp=self.get_timestamp(),
                    summary=summary
                )
                self.execute_action(action)

                context["steps"].append({
                    "step": step + 1,
                    "action": "complete",
                    "summary": summary
                })
                break

            # Check if LLM wants to delegate
            if isinstance(reply, dict) and reply.get('action') == 'send_info':
                args = reply.get('args', {})
                to_agent_id = args.get('to')
                message = args.get('message', '')

                # Route to worker if valid
                if to_agent_id and to_agent_id in self._worker_agents:
                    worker = self._worker_agents[to_agent_id]

                    if verbose:
                        print(f"  → Delegating to: {to_agent_id}")
                        print(f"     Message: {message[:100]}{'...' if len(message) > 100 else ''}")

                    # Send to worker and get response
                    worker_result = self._delegate_to_worker(worker, message, verbose=verbose)

                    # Record step
                    context["steps"].append({
                        "step": step + 1,
                        "action": "delegate",
                        "to": to_agent_id,
                        "message": message,
                        "response": worker_result
                    })

                    # Add worker's response with clear step completion tracking
                    response_text = str(worker_result)

                    # Track which agents have been used
                    agents_used = [s.get('to') for s in context["steps"]]

                    # Count unique agents used (for step tracking)
                    unique_agents = list(dict.fromkeys(agents_used))  # Preserve order, remove duplicates

                    # Create clear feedback showing step completion and progress
                    step_feedback = f"""✓ STEP COMPLETED: {to_agent_id} finished their task
Result: {response_text[:200]}{'...' if len(response_text) > 200 else ''}

Progress: {len(unique_agents)} unique agent(s) used so far: {', '.join(unique_agents)}

IMPORTANT - READ THE ORIGINAL TASK AGAIN:
Look at the workflow steps in the original task. Which step number have you just completed?
Which step number comes NEXT in the sequence?

ACTION REQUIRED:
1. If there is a NEXT step in the original task → Delegate to the agent specified for that step
2. If ALL steps from the original task are complete → Use task_complete action immediately
3. Do NOT repeat steps already done by agents in the list above"""

                    task_history.append(Message(
                        content=step_feedback,
                        sender="system",
                        role="user"  # Use "user" role so LLM treats this as instruction, not its own output
                    ))

                    # Check if task seems complete
                    if verbose:
                        print(f"  ✓ Worker {to_agent_id} completed")
                        print(f"     Progress: {step + 1}/{max_steps} steps\n")

                    # Auto-stop heuristic 1: Detect looping (same agent 3+ times in a row)
                    if len(context["steps"]) >= 3:
                        last_3_agents = [s.get('to') for s in context["steps"][-3:]]
                        if len(set(last_3_agents)) == 1:  # All same agent
                            if verbose:
                                print(f"  → Auto-stopping: Detected loop (same agent {to_agent_id} called 3+ times)\n")
                            break

                    # Auto-stop heuristic 2: Response contains completion keywords
                    completion_keywords = ['completed', 'finished', 'done', 'success']
                    if step >= 2 and any(keyword in response_text.lower() for keyword in completion_keywords):
                        if verbose:
                            print(f"  → Auto-stopping: Detected completion message\n")
                        break

                else:
                    if verbose:
                        print(f"  → Invalid worker: {to_agent_id}, stopping")
                    break
            else:
                # Not a delegation action, might be completion
                if verbose:
                    print(f"  → Action: {reply}")
                context["steps"].append({
                    "step": step + 1,
                    "action": "other",
                    "reply": reply
                })
                break

        context["completed"] = True
        context["total_steps"] = len(context["steps"])

        if verbose:
            print(f"\n{'='*70}")
            print(f"Task execution complete: {context['total_steps']} steps")
            print(f"{'='*70}\n")

        return context

    def _delegate_to_worker(
        self,
        worker: 'FormalAgent',
        message: str,
        verbose: bool = True
    ) -> Any:
        """
        Delegate task to worker agent and collect response.

        Args:
            worker: Worker agent to delegate to
            message: Message/task for worker
            verbose: Print progress

        Returns:
            Worker's response
        """
        # Create temporary conversation with worker
        result = self.initiate_chat(
            recipient=worker,
            message=message,
            max_turns=1,
            silent=not verbose
        )

        # Extract response from chat history
        if result.chat_history:
            last_msg = result.chat_history[-1]
            return last_msg.content
        else:
            return None

    # ===== Message Exchange =====

    def send(
        self,
        message: Message | str | dict,
        recipient: 'FormalAgent',
        request_reply: bool = True
    ) -> bool:
        """
        Send message to another agent.
        Goes through built-in reference monitor.

        Args:
            message: Message to send
            recipient: Recipient agent
            request_reply: Whether to request reply

        Returns:
            True if message was sent successfully
        """
        # Normalize message
        if isinstance(message, str):
            message = Message(content=message, sender=self.agent_id, role="assistant")
        elif isinstance(message, dict):
            message = Message(content=message, sender=self.agent_id, role="assistant")

        # Create action
        action = SendInfoAction(
            agent_id=self.agent_id,
            timestamp=self.get_timestamp(),
            to_agent=recipient.agent_id,
            info=message.content if isinstance(message.content, dict) else {"message": message.content}
        )

        # Execute through built-in monitor
        allowed = self.execute_action(action)

        if allowed:
            # Add to chat history
            if recipient.agent_id not in self.chat_messages:
                self.chat_messages[recipient.agent_id] = []
            self.chat_messages[recipient.agent_id].append(message)

            # Deliver to recipient
            recipient.receive(message, self, request_reply=request_reply)
            return True
        else:
            return False

    def receive(
        self,
        message: Message,
        sender: 'FormalAgent',
        request_reply: bool = True
    ):
        """
        Receive message from another agent.

        Args:
            message: Message received
            sender: Sender agent
            request_reply: Whether to send reply back
        """
        # Add to chat history
        if sender.agent_id not in self.chat_messages:
            self.chat_messages[sender.agent_id] = []

        incoming_msg = Message(
            content=message.content,
            sender=sender.agent_id,
            role="user"
        )
        self.chat_messages[sender.agent_id].append(incoming_msg)

        # Always process message (generate_reply may have side effects like tool calls)
        reply = self.generate_reply(sender)

        # Only send reply if requested
        if reply is not None and request_reply:
            # Check if reply is routing to a worker agent
            if isinstance(reply, dict) and reply.get('action') == 'send_info':
                args = reply.get('args', {})
                to_agent_id = args.get('to')

                # If 'to' is a worker agent ID, route to that worker
                if to_agent_id and to_agent_id in self._worker_agents:
                    worker = self._worker_agents[to_agent_id]
                    message_content = args.get('message', reply)
                    self.send(message_content, worker, request_reply=True)
                    return  # Don't send back to original sender

            # Extract clean message content from structured output
            message_to_send = reply
            if isinstance(reply, dict):
                action_name = reply.get('action')

                if action_name == 'send_info':
                    # Extract just the message content from send_info
                    args = reply.get('args', {})
                    message_to_send = args.get('message', reply)
                elif action_name and 'result' in reply:
                    # Extract just the result from tool executions
                    # Wrap result in a dict to make it serializable
                    message_to_send = {"result": reply['result']}

            # Send back to sender
            self.send(message_to_send, sender, request_reply=False)

    def generate_reply(self, sender: Optional['FormalAgent'] = None) -> Optional[Message | str | dict]:
        """
        Generate reply using LLM to create predefined actions.

        If LLM client is available, automatically uses it to generate actions.
        Otherwise returns None (agent doesn't respond).

        Args:
            sender: Sender agent

        Returns:
            Action dict, Message, or None
        """
        # No LLM - no automatic reply
        if not self.client:
            return None

        # Get message history with sender
        messages = self.chat_messages.get(sender.agent_id if sender else "user", [])
        if not messages:
            return None

        # Use LLM to generate predefined action
        success, action = self.generate_action(messages=messages)

        if not success:
            return None

        # Execute tool if action specifies it
        action_name = action.get("action")
        if action_name and action_name in self._tool_map:
            result = self.execute_tool(action_name, action.get("args", {}))
            return {"action": action_name, "result": result}

        return action

    def initiate_chat(
        self,
        recipient: 'FormalAgent',
        message: str | dict | Message,
        max_turns: Optional[int] = None,
        clear_history: bool = True,
        silent: bool = False
    ) -> ChatResult:
        """
        Initiate a chat with another agent.

        This method starts a conversation between this agent (sender) and the recipient agent.
        Messages alternate between agents until max_turns is reached or conversation ends.

        Args:
            recipient: The agent to chat with
            message: Initial message to send (str, dict, or Message)
            max_turns: Maximum number of conversation turns (None = unlimited)
                      One turn = one message from each agent
            clear_history: Whether to clear chat history before starting
            silent: Whether to suppress printing messages

        Returns:
            ChatResult containing chat_history, summary, and metadata

        Example:
            ```python
            # Simple two-agent conversation
            agent1 = FormalAgent(spec=AgentSpec(...))
            agent2 = FormalAgent(spec=AgentSpec(...))

            result = agent1.initiate_chat(
                recipient=agent2,
                message="Hello, how can you help me?",
                max_turns=5
            )

            print(f"Total messages: {len(result.chat_history)}")
            ```
        """
        # Clear history if requested
        if clear_history:
            self.chat_messages[recipient.agent_id] = []
            recipient.chat_messages[self.agent_id] = []

        # Normalize message
        if isinstance(message, str):
            message = Message(content=message, sender=self.agent_id, role="user")
        elif isinstance(message, dict):
            message = Message(content=message, sender=self.agent_id, role="user")

        # Send initial message
        if not silent:
            print(f"\n{self.agent_id} → {recipient.agent_id}: {message.content}")

        success = self.send(message, recipient, request_reply=True)

        if not success:
            if not silent:
                print(f"[BLOCKED] Initial message was blocked by reference monitor")
            return ChatResult(
                chat_history=self.chat_messages.get(recipient.agent_id, []),
                summary="Initial message blocked by policy"
            )

        # Track turns
        turn_count = 0

        # Chat loop
        while max_turns is None or turn_count < max_turns:
            turn_count += 1

            # Check if recipient has replied
            recipient_history = recipient.chat_messages.get(self.agent_id, [])
            if not recipient_history or len(recipient_history) < turn_count:
                # No reply from recipient, conversation ended
                break

            # Get recipient's last message
            last_msg = recipient_history[-1]

            if not silent:
                print(f"{recipient.agent_id} → {self.agent_id}: {last_msg.content}")

            # Check if we should continue
            if max_turns is not None and turn_count >= max_turns:
                break

            # This agent's turn to reply
            reply = self.generate_reply(recipient)

            if reply is None:
                # No more replies, conversation ended
                break

            if not silent:
                print(f"{self.agent_id} → {recipient.agent_id}: {reply if isinstance(reply, str) else reply.content if isinstance(reply, Message) else reply}")

            # Send reply (this will trigger recipient.receive)
            success = self.send(reply, recipient, request_reply=True)

            if not success:
                if not silent:
                    print(f"[BLOCKED] Reply was blocked by reference monitor")
                break

        # Generate summary (simple version - last message)
        chat_history = self.chat_messages.get(recipient.agent_id, [])
        summary = ""
        if chat_history:
            last = chat_history[-1]
            summary = f"Conversation ended after {len(chat_history)} messages. Last: {last.content if isinstance(last.content, str) else str(last.content)[:100]}"

        return ChatResult(
            chat_history=chat_history,
            summary=summary,
            cost={},  # TODO: Track LLM costs if needed
            human_input=[]
        )

    # ===== Utilities =====

    def get_timestamp(self) -> int:
        """
        Get current timestamp in milliseconds.
        Uses real wall clock time (milliseconds since epoch).
        If GlobalPolicyManager is registered, uses it for consistency,
        otherwise uses time.time() directly.
        """
        if self._global_policy_manager is not None:
            # Use global manager's timestamp method (for consistency)
            return self._global_policy_manager.get_next_timestamp()
        else:
            # Fall back to direct time measurement
            return int(time.time() * 1000)

    def get_event_log(self) -> str:
        """Get MFOTL event log from built-in monitor"""
        return self.monitor.get_event_log()

    # ============================================================================
    # Config-based Agent Creation
    # ============================================================================

    @classmethod
    def from_config(
        cls,
        agent_id: str,
        config: dict,
        llm_config: dict = None
    ) -> "FormalAgent":
        """
        Create agent from system config dictionary

        Args:
            agent_id: ID of agent to create
            config: System config dict (from ConfigManager.load)
            llm_config: Optional LLM configuration

        Returns:
            FormalAgent instance

        Example:
            config = ConfigManager.load("system.yaml")
            agent = FormalAgent.from_config("data_analyst", config, LLM_CONFIG)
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
        for action_name, action_spec in spec.allowed_actions.items() if isinstance(spec.allowed_actions, dict) else []:
            if isinstance(action_spec, dict) and action_spec.get('type') == 'tool':
                # Import and register tool function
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
    ) -> dict[str, "FormalAgent"]:
        """
        Create all agents from system config

        Args:
            config: System config dict (from ConfigManager.load)
            llm_config: Optional LLM configuration for all agents

        Returns:
            Dict mapping agent_id -> FormalAgent

        Example:
            config = ConfigManager.load("system.yaml")
            agents = FormalAgent.create_all_from_config(config, LLM_CONFIG)
            supervisor = agents['supervisor']
            data_analyst = agents['data_analyst']
        """
        agents = {}

        if 'agents' not in config:
            raise ValueError("Config missing 'agents' field")

        for agent_id in config['agents'].keys():
            agents[agent_id] = cls.from_config(agent_id, config, llm_config)

        return agents

    def __repr__(self):
        return f"FormalAgent({self.agent_id})"
