"""
Action Generator - LLM-based action/schema generation for multi-agent systems

Generates:
1. YAML config (message schemas for agent enforcement)
2. .sig file (action signatures for MonPoly policy enforcement)

Both are derived from the same source - the allowed actions for each agent.
"""

import json
import yaml
import re
from pathlib import Path
from typing import Any, Optional
from dataclasses import dataclass, field
from openai import OpenAI


def extract_schemas(send_info_config: dict) -> dict:
    """
    Extract message schemas from send_info config.

    Supports two formats:
    1. Old format: schemas nested under 'message_schemas' key
    2. New format: schemas directly in send_info_config (identified by having 'params' or 'description')

    Returns:
        dict mapping message_type name to schema definition
    """
    if not isinstance(send_info_config, dict):
        return {}

    # Old format: nested under 'message_schemas'
    if 'message_schemas' in send_info_config:
        return send_info_config.get('message_schemas', {})

    # New format: schemas directly in send_info_config
    # A schema entry has 'params' (or legacy 'required_fields') or 'description'
    schemas = {}
    for key, value in send_info_config.items():
        if isinstance(value, dict) and ('params' in value or 'required_fields' in value or 'description' in value):
            schemas[key] = value
    return schemas


@dataclass
class ToolInfo:
    """Information about a tool/action"""
    name: str
    description: str
    params: dict  # {param_name: {"type": type_name}}
    return_schema: dict  # Schema describing what the tool returns


@dataclass
class AgentInfo:
    """Information about an agent"""
    agent_id: str
    description: str
    tools: list[ToolInfo] = None


@dataclass
class ActionDefinition:
    """Single action definition for policy enforcement"""
    name: str
    params: list[tuple[str, str]]  # [(param_name, type)]

    def to_sig(self) -> str:
        """Convert to MonPoly .sig format"""
        params_str = ",".join([f"{name}:{ptype}" for name, ptype in self.params])
        return f"{self.name}({params_str})"


@dataclass
class ActionConfig:
    """Generated action configuration"""
    config: dict  # YAML config for agent enforcement
    actions: list[ActionDefinition]  # Parsed actions for .sig
    yaml_path: Optional[str] = None
    sig_path: Optional[str] = None


class ActionGenerator:
    """
    Generates and loads action definitions for multi-agent systems.

    Outputs:
    - YAML config: message schemas for agent enforcement
    - .sig file: action signatures for MonPoly policy checking

    Usage:
        generator = ActionGenerator(llm_config={...})

        # Generate new config (simplified interface)
        result = generator.generate(
            task_description="Patient outreach for diabetes prevention",
            agents=[supervisor, data_analyst, outreach_agent],
        )

        # Load existing config
        result = generator.load("usecase_hospitalgpt/hospitalgpt.yaml")

        # Generate or load if exists
        result = generator.generate_or_load(
            task_description="...",
            agents=[...],
            output_dir="usecase_hospitalgpt/"
        )
    """

    def __init__(self, llm_config: dict):
        """
        Initialize ActionGenerator.

        Args:
            llm_config: Dict with keys: model, base_url, api_key
        """
        self.llm_config = llm_config
        self.client = OpenAI(
            base_url=llm_config.get("base_url"),
            api_key=llm_config.get("api_key", "dummy")
        )
        self.model = llm_config.get("model")

    # =========================================================================
    # Public API
    # =========================================================================

    def generate(
        self,
        task_description: str,
        agents: list = None,
        output_dir: str = None,
        use_case_name: str = "actions",
        force: bool = False,
        # Deprecated: for backward compatibility
        agent_infos: list[AgentInfo] = None
    ) -> ActionConfig:
        """
        Generate action config and .sig file using LLM.

        Args:
            task_description: Description of the multi-agent task
            agents: List of AG2FormalAgent objects (preferred)
            output_dir: Directory to save outputs (optional, uses current dir if not specified)
            use_case_name: Base name for output files
            force: If True, regenerate even if files exist
            agent_infos: (Deprecated) List of AgentInfo objects - use 'agents' instead

        Returns:
            ActionConfig with config dict, actions list, and file paths
        """
        # Handle backward compatibility
        if agent_infos is not None and agents is None:
            infos = agent_infos
        elif agents is not None:
            infos = self._extract_agent_info(agents)
        else:
            raise ValueError("Either 'agents' or 'agent_infos' must be provided")

        # Default output_dir to current directory
        if output_dir is None:
            output_dir = "."

        output_path = Path(output_dir)
        output_path.mkdir(parents=True, exist_ok=True)

        yaml_path = output_path / f"{use_case_name}.yaml"
        sig_path = output_path / f"{use_case_name}.sig"

        # Check if already exists
        if yaml_path.exists() and not force:
            print(f"✓ Loading existing config: {yaml_path}")
            return self.load(str(yaml_path))

        print(f"Generating actions for: {use_case_name}")
        print(f"Task: {task_description[:100]}...")
        print(f"Agents: {[a.agent_id for a in infos]}")
        print()

        # Generate YAML config via LLM
        config = self._generate_config(task_description, infos)

        # Extract actions from config and tools
        actions = self._extract_actions(config, infos)

        # Save files
        self._save_yaml(config, yaml_path)
        self._save_sig(actions, sig_path, config=config, agent_infos=infos)

        print(f"✓ Config saved: {yaml_path}")
        print(f"✓ Sig saved: {sig_path}")

        return ActionConfig(
            config=config,
            actions=actions,
            yaml_path=str(yaml_path),
            sig_path=str(sig_path)
        )

    def load(self, yaml_path: str) -> ActionConfig:
        """
        Load existing action config from YAML file.

        Args:
            yaml_path: Path to .yaml config file

        Returns:
            ActionConfig with config dict and actions list
        """
        yaml_path = Path(yaml_path)
        sig_path = yaml_path.with_suffix(".sig")

        # Load YAML config
        with open(yaml_path, "r") as f:
            config = yaml.safe_load(f)

        # Load .sig if exists, otherwise extract from config
        if sig_path.exists():
            actions = self._load_sig(sig_path)
        else:
            actions = self._extract_actions_from_config(config)

        return ActionConfig(
            config=config,
            actions=actions,
            yaml_path=str(yaml_path),
            sig_path=str(sig_path) if sig_path.exists() else None
        )

    def regenerate_sig(self, yaml_path: str, agent_infos: list[AgentInfo] = None) -> str:
        """
        Regenerate .sig file from existing YAML config with comments.

        Args:
            yaml_path: Path to existing .yaml config file
            agent_infos: Optional AgentInfo list (for tool info)

        Returns:
            Path to generated .sig file
        """
        yaml_path = Path(yaml_path)
        sig_path = yaml_path.with_suffix(".sig")

        # Load config
        with open(yaml_path, "r") as f:
            config = yaml.safe_load(f)

        # Extract actions
        if agent_infos:
            actions = self._extract_actions(config, agent_infos)
        else:
            actions = self._extract_actions_from_config(config)

        # Add task_complete if not present (built-in predicate)
        if not any(a.name == "task_complete" for a in actions):
            actions.append(ActionDefinition(
                name="task_complete",
                params=[("agent", "string"), ("summary", "string")]
            ))

        # Save with comments
        self._save_sig(actions, sig_path, config=config, agent_infos=agent_infos)

        print(f"✓ Sig regenerated: {sig_path}")
        return str(sig_path)

    def generate_or_load(
        self,
        task_description: str,
        agents: list = None,
        output_dir: str = ".",
        use_case_name: str = "actions",
        # Deprecated: for backward compatibility
        agent_infos: list[AgentInfo] = None
    ) -> ActionConfig:
        """
        Generate actions if not exist, otherwise load existing.

        Args:
            task_description: Description of the task
            agents: List of AG2FormalAgent objects (preferred)
            output_dir: Directory for output files
            use_case_name: Base name for files
            agent_infos: (Deprecated) List of AgentInfo objects - use 'agents' instead

        Returns:
            ActionConfig
        """
        yaml_path = Path(output_dir) / f"{use_case_name}.yaml"

        if yaml_path.exists():
            return self.load(str(yaml_path))
        else:
            return self.generate(
                task_description=task_description,
                agents=agents,
                output_dir=output_dir,
                use_case_name=use_case_name,
                agent_infos=agent_infos
            )

    def _extract_agent_info(self, agents: list) -> list[AgentInfo]:
        """
        Extract AgentInfo from AG2FormalAgent instances.

        Args:
            agents: List of AG2FormalAgent objects

        Returns:
            List of AgentInfo objects
        """
        agent_infos = []

        for agent in agents:
            agent_id = agent.spec.agent_id
            description = agent.spec.description

            tools = []
            for action_name, action_spec in agent.spec.allowed_actions.items():
                if isinstance(action_spec, dict) and action_spec.get("type") == "tool":
                    tools.append(ToolInfo(
                        name=action_name,
                        description=action_spec.get("description", ""),
                        params=action_spec.get("params", {}),
                        return_schema=action_spec.get("return_schema", {})
                    ))

            agent_infos.append(AgentInfo(
                agent_id=agent_id,
                description=description,
                tools=tools or None
            ))

        return agent_infos

    # Deprecated alias for backward compatibility
    def extract_agent_info_from_specs(self, agents: list) -> list[AgentInfo]:
        """Deprecated: Use generator.generate(agents=agents) directly instead."""
        return self._extract_agent_info(agents)

    # =========================================================================
    # LLM Generation
    # =========================================================================

    def _generate_config(self, task_description: str, agent_infos: list[AgentInfo]) -> dict:
        """Generate YAML config via LLM (send_info schemas only), then attach tools from code"""
        prompt = self._build_prompt(task_description, agent_infos)

        for attempt in range(3):
            print(f"Calling LLM (attempt {attempt + 1}/3)...")

            response = self.client.chat.completions.create(
                model=self.model,
                messages=[
                    {"role": "system", "content": "You are a configuration expert. Generate valid YAML only."},
                    {"role": "user", "content": prompt}
                ],
                temperature=0.3
            )

            content = response.choices[0].message.content

            # Extract YAML from markdown
            if "```yaml" in content:
                content = content.split("```yaml")[1].split("```")[0].strip()
            elif "```" in content:
                content = content.split("```")[1].split("```")[0].strip()

            try:
                config = yaml.safe_load(content)
                if self._validate_config(config):
                    print("✓ Valid config generated (send_info schemas)")
                    # Attach tools from code (not LLM-generated)
                    config = self._attach_tools_to_config(config, agent_infos)
                    print("✓ Tools attached from code")
                    return config
            except yaml.YAMLError as e:
                print(f"⚠️ YAML error: {e}")
                continue

        raise ValueError("Failed to generate valid config after 3 attempts")

    def _attach_tools_to_config(self, config: dict, agent_infos: list[AgentInfo]) -> dict:
        """
        Attach tool definitions from code to the LLM-generated config.

        Tools are extracted precisely from agent_infos, not generated by LLM.
        This avoids parameter order/type mismatches.
        """
        # Build agent_id -> tools mapping
        agent_tools = {}
        for agent in agent_infos:
            if agent.tools:
                agent_tools[agent.agent_id] = agent.tools

        # Attach tools to each agent's allowed_actions
        for agent_id, agent_config in config.get("agents", {}).items():
            if agent_id in agent_tools:
                allowed_actions = agent_config.get("allowed_actions", {})

                for tool in agent_tools[agent_id]:
                    # Build tool definition from code
                    tool_def = {
                        "type": "tool",
                        "description": tool.description,
                        "params": {}
                    }

                    # Add params in sorted order (matches to_mfotl() output)
                    for param_name in sorted(tool.params.keys()):
                        param_info = tool.params[param_name]
                        tool_def["params"][param_name] = {
                            "type": param_info.get("type", "str")
                        }

                    # Add return schema if provided
                    if tool.return_schema:
                        tool_def["return_schema"] = tool.return_schema

                    # Insert tool at the beginning of allowed_actions
                    allowed_actions[tool.name] = tool_def

                agent_config["allowed_actions"] = allowed_actions

        return config

    def _build_prompt(self, task_description: str, agent_infos: list[AgentInfo]) -> str:
        """Build LLM prompt for send_info schema generation only (tools attached separately)"""
        agents_desc = []
        for agent in agent_infos:
            text = f"Agent: {agent.agent_id}\n  Description: {agent.description}\n"
            if agent.tools:
                text += "  Has tools:\n"
                for tool in agent.tools:
                    params_str = ", ".join(f"{k}: {v.get('type', 'any')}" for k, v in tool.params.items())
                    text += f"    - {tool.name}({params_str}) → {json.dumps(tool.return_schema)}\n"
            else:
                text += "  Has tools: None\n"
            agents_desc.append(text)

        return f"""Generate send_info message schemas for a multi-agent system.

TASK DESCRIPTION:
{task_description}

AGENTS:
{chr(10).join(agents_desc)}

IMPORTANT: Only generate send_info message schemas. Do NOT generate tool definitions - tools will be attached automatically from code.

OUTPUT FORMAT (YAML):
```yaml
system:
  name: "SystemName"
  description: "System description"
  task: "Task description"

agents:
  agent_id:
    description: "Agent description"
    allowed_actions:
      send_info:
        message_type_name:
          description: "What this message is for"
          params:
            field_name:
              type: "str|int|list|dict"
```

RULES:
1. Only generate send_info schemas - tools will be added separately
2. For agents WITH tools: design message schemas that convey tool results to other agents
3. For agents WITHOUT tools: design message schemas based on their role
4. Use descriptive message_type names (e.g., selection_criteria, task_delegation, outreach_report)
5. Do NOT include allow_extra_fields (strict schema enforcement)
6. Do NOT include tool definitions in allowed_actions
7. Message schemas go DIRECTLY under send_info (not nested under message_schemas key)

Generate the YAML config (send_info schemas only):"""

    def _validate_config(self, config: dict) -> bool:
        """Validate config structure"""
        if not config:
            return False
        if "agents" not in config:
            return False
        for agent_id, agent_config in config.get("agents", {}).items():
            if "allowed_actions" not in agent_config:
                return False
        return True

    # =========================================================================
    # Action Extraction
    # =========================================================================

    def _extract_actions(self, config: dict, agent_infos: list[AgentInfo]) -> list[ActionDefinition]:
        """
        Extract ActionDefinitions from tools and message schemas for .sig file.

        IMPORTANT: Parameters are sorted alphabetically by name to match
        the to_mfotl() output in ag2_formal_agent.py which also sorts by key.

        For send_info, we generate typed predicates from message_schemas:
        - send_{message_type}(from, to, field1, field2, ...)
        This enables field-level MFOTL policies.
        """
        actions = []
        seen = set()

        # Extract from tools (parameters in sorted order)
        for agent in agent_infos:
            if agent.tools:
                for tool in agent.tools:
                    if tool.name not in seen:
                        # Start with agent parameter
                        params = [("agent", "string")]

                        # Add tool params in SORTED order (matches to_mfotl())
                        for param_name in sorted(tool.params.keys()):
                            param_info = tool.params[param_name]
                            ptype = param_info.get("type", "string")

                            # Normalize types for MonPoly
                            if ptype in ("str", "string"):
                                ptype = "string"
                            elif ptype in ("int", "integer"):
                                ptype = "int"
                            else:
                                ptype = "string"  # Default complex types to string

                            params.append((param_name, ptype))

                        actions.append(ActionDefinition(name=tool.name, params=params))
                        seen.add(tool.name)

        # Extract typed predicates from message_schemas (instead of generic send_info)
        # This enables field-level MFOTL policies like "don't send phone to epidemiologist"
        for agent_id, agent_config in config.get('agents', {}).items():
            # Collect return_schemas from tools for list item structure lookup
            return_schemas = {}
            for action_name, action_spec in agent_config.get('allowed_actions', {}).items():
                if isinstance(action_spec, dict) and action_spec.get('type') == 'tool':
                    rs = action_spec.get('return_schema', {})
                    for key, value in rs.items():
                        if isinstance(value, list) and value and isinstance(value[0], dict):
                            return_schemas[key] = value[0]  # Store item structure

            send_info_config = agent_config.get('allowed_actions', {}).get('send_info', {})
            schemas = extract_schemas(send_info_config)
            for message_type, schema in schemas.items():
                predicate_name = f"send_{message_type}"
                if predicate_name in seen:
                    continue

                # Build predicate: send_{message_type}(from, to, field1, field2, ...)
                predicate_params = [("from", "string"), ("to", "string")]
                seen_fields = {"from", "to"}  # Track seen field names to avoid duplicates

                # Support both 'params' and legacy 'required_fields'
                schema_params = schema.get('params', schema.get('required_fields', {}))
                for field_name in sorted(schema_params.keys()):
                    field_spec = schema_params[field_name]
                    field_type = field_spec.get('type', 'str') if isinstance(field_spec, dict) else field_spec

                    # Generic list expansion: if field is 'list' and we have item structure from return_schema
                    if field_type in ('list',) and field_name in return_schemas:
                        # Expand list item fields in sorted order
                        item_schema = return_schemas[field_name]
                        for item_field in sorted(item_schema.keys()):
                            if item_field in seen_fields:
                                continue  # Skip duplicate fields
                            item_type = item_schema[item_field]
                            if item_type in ('int', 'integer'):
                                predicate_params.append((item_field, "int"))
                            else:
                                predicate_params.append((item_field, "string"))
                            seen_fields.add(item_field)
                    elif field_name in seen_fields:
                        continue  # Skip duplicate fields
                    elif field_type in ('str', 'string'):
                        predicate_params.append((field_name, "string"))
                        seen_fields.add(field_name)
                    elif field_type in ('int', 'integer'):
                        predicate_params.append((field_name, "int"))
                        seen_fields.add(field_name)
                    else:
                        predicate_params.append((field_name, "string"))  # Default to string
                        seen_fields.add(field_name)

                actions.append(ActionDefinition(name=predicate_name, params=predicate_params))
                seen.add(predicate_name)

        # Note: send_broadcast removed - all formal communication uses typed schemas
        # Initial task messages from user/system are not logged

        return actions

    def _extract_actions_from_config(self, config: dict) -> list[ActionDefinition]:
        """Extract actions from config only (when loading without agent_infos)"""
        actions = []
        seen = set()

        # Extract typed predicates from message_schemas
        for agent_id, agent_config in config.get('agents', {}).items():
            # Extract tool actions
            for action_name, action_spec in agent_config.get('allowed_actions', {}).items():
                if isinstance(action_spec, dict) and action_spec.get('type') == 'tool':
                    if action_name not in seen:
                        params = [("agent", "string")]
                        tool_params = action_spec.get('params', {})
                        for param_name in sorted(tool_params.keys()):
                            param_info = tool_params[param_name]
                            ptype = param_info.get('type', 'string') if isinstance(param_info, dict) else param_info
                            if ptype in ('str', 'string'):
                                ptype = 'string'
                            elif ptype in ('int', 'integer'):
                                ptype = 'int'
                            else:
                                ptype = 'string'
                            params.append((param_name, ptype))
                        actions.append(ActionDefinition(name=action_name, params=params))
                        seen.add(action_name)

            # Collect return_schemas from tools for list item structure lookup
            return_schemas = {}
            for action_name, action_spec in agent_config.get('allowed_actions', {}).items():
                if isinstance(action_spec, dict) and action_spec.get('type') == 'tool':
                    rs = action_spec.get('return_schema', {})
                    for key, value in rs.items():
                        if isinstance(value, list) and value and isinstance(value[0], dict):
                            return_schemas[key] = value[0]  # Store item structure

            # Extract send_info message schemas as typed predicates
            send_info_config = agent_config.get('allowed_actions', {}).get('send_info', {})
            schemas = extract_schemas(send_info_config)
            for message_type, schema in schemas.items():
                predicate_name = f"send_{message_type}"
                if predicate_name in seen:
                    continue

                predicate_params = [("from", "string"), ("to", "string")]
                seen_fields = {"from", "to"}  # Track seen field names to avoid duplicates

                # Support both 'params' and legacy 'required_fields'
                schema_params = schema.get('params', schema.get('required_fields', {}))
                for field_name in sorted(schema_params.keys()):
                    field_spec = schema_params[field_name]
                    field_type = field_spec.get('type', 'str') if isinstance(field_spec, dict) else field_spec

                    # Generic list expansion: if field is 'list' and we have item structure from return_schema
                    if field_type in ('list',) and field_name in return_schemas:
                        # Expand list item fields in sorted order
                        item_schema = return_schemas[field_name]
                        for item_field in sorted(item_schema.keys()):
                            if item_field in seen_fields:
                                continue  # Skip duplicate fields
                            item_type = item_schema[item_field]
                            if item_type in ('int', 'integer'):
                                predicate_params.append((item_field, "int"))
                            else:
                                predicate_params.append((item_field, "string"))
                            seen_fields.add(item_field)
                    elif field_name in seen_fields:
                        continue  # Skip duplicate fields
                    elif field_type in ('str', 'string'):
                        predicate_params.append((field_name, "string"))
                        seen_fields.add(field_name)
                    elif field_type in ('int', 'integer'):
                        predicate_params.append((field_name, "int"))
                        seen_fields.add(field_name)
                    else:
                        predicate_params.append((field_name, "string"))
                        seen_fields.add(field_name)

                actions.append(ActionDefinition(name=predicate_name, params=predicate_params))
                seen.add(predicate_name)

        # Note: send_broadcast removed - all formal communication uses typed schemas

        return actions

    # =========================================================================
    # File I/O
    # =========================================================================

    def _save_yaml(self, config: dict, path: Path) -> None:
        """Save config to YAML file"""
        with open(path, "w") as f:
            yaml.dump(config, f, default_flow_style=False, sort_keys=False)

    def _save_sig(
        self,
        actions: list[ActionDefinition],
        path: Path,
        config: dict = None,
        agent_infos: list[AgentInfo] = None
    ) -> None:
        """
        Save actions to .sig file with descriptive comments.

        Comments include:
        - Header with system name and description
        - Section comments grouping predicates by type (tools vs messages)
        - Agent-specific comments for message predicates
        """
        with open(path, "w") as f:
            # Header comment
            system_name = config.get("system", {}).get("name", "System") if config else "System"
            f.write(f"# {system_name} MFOTL Signature - Typed Predicates\n")
            f.write("# Generated from message_schemas in config\n")
            f.write("# Enables field-level MFOTL policies\n")
            f.write("\n")

            # Separate tool predicates from message predicates
            tool_actions = []
            message_actions = {}  # agent_id -> [actions]

            # Build agent -> message_types mapping from config
            agent_message_types = {}
            if config:
                for agent_id, agent_config in config.get("agents", {}).items():
                    send_info = agent_config.get("allowed_actions", {}).get("send_info", {})
                    schemas = extract_schemas(send_info)
                    for msg_type in schemas.keys():
                        agent_message_types[f"send_{msg_type}"] = agent_id

            # Categorize actions
            for action in actions:
                if action.name in agent_message_types:
                    agent_id = agent_message_types[action.name]
                    if agent_id not in message_actions:
                        message_actions[agent_id] = []
                    message_actions[agent_id].append(action)
                elif action.name == "send_broadcast":
                    # Handle separately at the end
                    pass
                elif action.name == "task_complete":
                    # Built-in predicate
                    pass
                else:
                    tool_actions.append(action)

            # Write tool predicates
            if tool_actions:
                f.write("# Tool predicates (from agent tools)\n")
                for action in tool_actions:
                    f.write(action.to_sig() + "\n")
                f.write("\n")

            # Write message predicates grouped by agent
            if message_actions:
                f.write("# Typed send_* predicates (from message_schemas)\n")
                for agent_id, agent_actions in message_actions.items():
                    f.write(f"# {agent_id} message types\n")
                    for action in agent_actions:
                        f.write(action.to_sig() + "\n")
                    f.write("\n")

            # Write generic broadcast predicate
            broadcast_action = next((a for a in actions if a.name == "send_broadcast"), None)
            if broadcast_action:
                f.write("# Generic broadcast for non-schema messages\n")
                f.write(broadcast_action.to_sig() + "\n")
                f.write("\n")

            # Write built-in predicates
            task_complete = next((a for a in actions if a.name == "task_complete"), None)
            if task_complete:
                f.write("# Built-in predicates\n")
                f.write(task_complete.to_sig() + "\n")

    def _load_sig(self, path: Path) -> list[ActionDefinition]:
        """Load actions from .sig file"""
        actions = []
        with open(path, "r") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue

                match = re.match(r"(\w+)\(([^)]*)\)", line)
                if match:
                    name = match.group(1)
                    params_str = match.group(2)
                    params = []
                    if params_str:
                        for param in params_str.split(","):
                            if ":" in param:
                                pname, ptype = param.split(":", 1)
                                params.append((pname.strip(), ptype.strip()))
                    actions.append(ActionDefinition(name=name, params=params))

        return actions
