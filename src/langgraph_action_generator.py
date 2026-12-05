#!/usr/bin/env python3
"""
LangGraph Action Generator

Core classes and functions for generating YAML and SIG files for LangGraph use cases.
This module extracts graph structure from built LangGraph workflows and uses LLM
to generate send_info message schemas.

Usage:
    from src.langgraph_action_generator import LangGraphActionGenerator, extract_from_formal_graph

    generator = LangGraphActionGenerator(llm_config)
    graph_info = extract_from_formal_graph(formal_graph)
    result = generator.generate(graph_info, output_dir, use_case_name)
"""

import inspect
import os
import re
import yaml
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from openai import OpenAI


# ============================================================================
# Data Classes
# ============================================================================

@dataclass
class ToolInfo:
    """Information about a tool"""
    name: str
    description: str
    params: dict  # {param_name: {"type": type_name}}
    return_schema: dict = field(default_factory=dict)


@dataclass
class NodeInfo:
    """Information about a LangGraph node"""
    node_id: str
    description: str
    tools: list[ToolInfo] = field(default_factory=list)
    # Edges: which nodes this node can send to
    sends_to: list[str] = field(default_factory=list)


@dataclass
class GraphInfo:
    """Information about a LangGraph workflow"""
    name: str
    description: str
    task: str
    nodes: list[NodeInfo] = field(default_factory=list)
    edges: list[tuple[str, str]] = field(default_factory=list)  # (from, to)


@dataclass
class ActionDefinition:
    """Single action definition for .sig file"""
    name: str
    params: list[tuple[str, str]]  # [(param_name, type)]
    is_tool: bool = False  # True if this is a tool predicate

    def to_sig(self) -> str:
        """Convert to MonPoly .sig format"""
        params_str = ",".join([f"{name}:{ptype}" for name, ptype in self.params])
        return f"{self.name}({params_str})"


@dataclass
class GenerationResult:
    """Result of config generation"""
    config: dict
    actions: list[ActionDefinition]
    yaml_path: str = None
    sig_path: str = None


# ============================================================================
# Tool Extraction from LangChain Tools
# ============================================================================

def extract_tool_info(tool) -> ToolInfo:
    """
    Extract ToolInfo from a LangChain tool.

    Args:
        tool: LangChain BaseTool or @tool decorated function

    Returns:
        ToolInfo with name, description, params
    """
    name = getattr(tool, 'name', tool.__name__ if hasattr(tool, '__name__') else str(tool))
    description = getattr(tool, 'description', '')

    # Try to get description from docstring
    if not description and hasattr(tool, '__doc__') and tool.__doc__:
        description = tool.__doc__.strip().split('\n')[0]

    # Extract parameters from args_schema or function signature
    params = {}

    # Try args_schema (Pydantic model)
    if hasattr(tool, 'args_schema') and tool.args_schema:
        schema = tool.args_schema
        if hasattr(schema, 'model_fields'):
            for field_name, field_info in schema.model_fields.items():
                # Get type annotation
                annotation = field_info.annotation
                type_name = _get_type_name(annotation)
                params[field_name] = {"type": type_name}
        elif hasattr(schema, '__fields__'):
            # Pydantic v1
            for field_name, field_info in schema.__fields__.items():
                type_name = _get_type_name(field_info.outer_type_)
                params[field_name] = {"type": type_name}

    # Fallback to function signature
    if not params:
        func = getattr(tool, 'func', tool)
        if callable(func):
            sig = inspect.signature(func)
            for param_name, param in sig.parameters.items():
                if param_name in ('self', 'cls'):
                    continue
                if param.annotation != inspect.Parameter.empty:
                    type_name = _get_type_name(param.annotation)
                else:
                    type_name = "str"
                params[param_name] = {"type": type_name}

    return ToolInfo(
        name=name,
        description=description,
        params=params
    )


def _get_type_name(annotation) -> str:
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


# ============================================================================
# Graph Info Extraction
# ============================================================================

def extract_graph_info(
    nodes: dict[str, dict],
    tools: dict[str, list],
    edges: list[tuple[str, str]],
    name: str = "System",
    description: str = "",
    task: str = ""
) -> GraphInfo:
    """
    Extract GraphInfo from node definitions and tools.

    Args:
        nodes: Dict of {node_id: {"description": str, ...}}
        tools: Dict of {node_id: [tool1, tool2, ...]}
        edges: List of (from_node, to_node) tuples
        name: System name
        description: System description
        task: Task description

    Returns:
        GraphInfo with all extracted information
    """
    # Build edge map: which nodes each node sends to
    sends_to_map = {}
    for from_node, to_node in edges:
        if from_node not in sends_to_map:
            sends_to_map[from_node] = []
        if to_node not in ('__start__', '__end__', 'START', 'END'):
            sends_to_map[from_node].append(to_node)

    # Build NodeInfo for each node
    node_infos = []
    for node_id, node_config in nodes.items():
        # Skip special nodes
        if node_id in ('__start__', '__end__', 'START', 'END'):
            continue

        # Get description
        desc = node_config.get('description', f"Node {node_id}")

        # Get tools for this node
        node_tools = []
        if node_id in tools:
            for tool in tools[node_id]:
                tool_info = extract_tool_info(tool)
                node_tools.append(tool_info)

        # Get sends_to from edges
        sends_to = sends_to_map.get(node_id, [])

        node_infos.append(NodeInfo(
            node_id=node_id,
            description=desc,
            tools=node_tools,
            sends_to=sends_to
        ))

    return GraphInfo(
        name=name,
        description=description,
        task=task,
        nodes=node_infos,
        edges=edges
    )


def extract_from_formal_graph(formal_graph, name: str = "System", task: str = "") -> GraphInfo:
    """
    Extract GraphInfo from a FormalStateGraph object.

    This is the preferred method - extracts everything from the built graph
    instead of requiring manual NODES/TOOLS/EDGES constants.

    Args:
        formal_graph: FormalStateGraph object from build_*_graph()
        name: System name
        task: Task description

    Returns:
        GraphInfo with nodes, tools, edges extracted from the graph
    """
    # Extract nodes and tools from formal.specs
    node_infos = []
    for node_id, spec in formal_graph.specs.items():
        # Convert tools dict to ToolInfo list
        node_tools = []
        for tool_name, tool_def in spec.tools.items():
            params = {}
            for param_name, param_spec in tool_def.get("params", {}).items():
                params[param_name] = {"type": param_spec.get("type", "str")}

            node_tools.append(ToolInfo(
                name=tool_name,
                description=tool_def.get("description", ""),
                params=params
            ))

        node_infos.append(NodeInfo(
            node_id=node_id,
            description=spec.description,
            tools=node_tools,
            sends_to=[]  # Will be filled from edges
        ))

    # Extract edges from graph
    edges = []
    builder = formal_graph.graph

    # Regular edges
    for from_node, to_node in builder.edges:
        if from_node not in ('__start__', '__end__') and to_node not in ('__start__', '__end__'):
            edges.append((from_node, to_node))

    # Conditional edges (branches)
    if hasattr(builder, 'branches'):
        for from_node, branch_dict in builder.branches.items():
            for branch_name, branch_spec in branch_dict.items():
                for key, to_node in branch_spec.ends.items():
                    if to_node not in ('__start__', '__end__'):
                        edges.append((from_node, to_node))

    # Update sends_to for each node
    sends_to_map = {}
    for from_node, to_node in edges:
        if from_node not in sends_to_map:
            sends_to_map[from_node] = []
        if to_node not in sends_to_map[from_node]:
            sends_to_map[from_node].append(to_node)

    for node_info in node_infos:
        node_info.sends_to = sends_to_map.get(node_info.node_id, [])

    # Get description from config if available
    description = ""
    if formal_graph.config:
        system_config = formal_graph.config.get("system", {})
        if not name or name == "System":
            name = system_config.get("name", name)
        description = system_config.get("description", "")
        if not task:
            task = system_config.get("task", "")

    return GraphInfo(
        name=name,
        description=description,
        task=task,
        nodes=node_infos,
        edges=edges
    )


# ============================================================================
# LLM-based Schema Generation
# ============================================================================

class LangGraphActionGenerator:
    """
    Generates YAML config and .sig file for LangGraph use cases.

    Similar to ActionGenerator but takes graph structure instead of AG2 agents.
    """

    # Default LLM config
    DEFAULT_LLM_CONFIG = {
        "model": "gpt-4o-mini",
        "base_url": None,
        "api_key": None,
    }

    def __init__(self, llm_config: dict = None):
        """
        Initialize generator.

        Args:
            llm_config: Dict with keys: model, base_url, api_key
        """
        self.llm_config = llm_config or self.DEFAULT_LLM_CONFIG
        self.client = OpenAI(
            base_url=self.llm_config.get("base_url"),
            api_key=self.llm_config.get("api_key") or os.environ.get("OPENAI_API_KEY", "dummy")
        )
        self.model = self.llm_config.get("model", "gpt-4o-mini")

    def generate(
        self,
        graph_info: GraphInfo,
        output_dir: str,
        use_case_name: str,
        force: bool = False
    ) -> GenerationResult:
        """
        Generate YAML config and .sig file.

        Args:
            graph_info: GraphInfo with nodes, tools, edges
            output_dir: Directory to save files
            use_case_name: Base name for files
            force: Overwrite existing files

        Returns:
            GenerationResult with config, actions, paths
        """
        output_path = Path(output_dir)
        output_path.mkdir(parents=True, exist_ok=True)

        yaml_path = output_path / f"{use_case_name}.yaml"
        sig_path = output_path / f"{use_case_name}.sig"

        # Check existing
        if yaml_path.exists() and not force:
            print(f"  Loading existing config: {yaml_path}")
            return self._load_existing(yaml_path, sig_path)

        print(f"  Generating config for: {use_case_name}")
        print(f"  Nodes: {[n.node_id for n in graph_info.nodes]}")

        # Generate YAML via LLM
        config = self._generate_config(graph_info)

        # Attach tools from code
        config = self._attach_tools(config, graph_info)

        # Extract actions for .sig
        actions = self._extract_actions(config, graph_info)

        # Save files
        self._save_yaml(config, yaml_path)
        self._save_sig(actions, sig_path, config, graph_info)

        print(f"  ✓ Config saved: {yaml_path}")
        print(f"  ✓ Sig saved: {sig_path}")

        return GenerationResult(
            config=config,
            actions=actions,
            yaml_path=str(yaml_path),
            sig_path=str(sig_path)
        )

    def _generate_config(self, graph_info: GraphInfo) -> dict:
        """Generate YAML config via LLM"""
        prompt = self._build_prompt(graph_info)

        for attempt in range(3):
            print(f"  Calling LLM (attempt {attempt + 1}/3)...")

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
                if self._validate_config(config, graph_info):
                    print("  ✓ Valid config generated")
                    return config
            except yaml.YAMLError as e:
                print(f"  ⚠️ YAML error: {e}")
                continue

        raise ValueError("Failed to generate valid config after 3 attempts")

    def _build_prompt(self, graph_info: GraphInfo) -> str:
        """Build LLM prompt for config generation"""
        nodes_desc = []
        for node in graph_info.nodes:
            text = f"Node: {node.node_id}\n"
            text += f"  Description: {node.description}\n"
            text += f"  Sends to: {node.sends_to}\n"
            if node.tools:
                text += "  Tools:\n"
                for tool in node.tools:
                    params_str = ", ".join(f"{k}: {v.get('type', 'any')}" for k, v in tool.params.items())
                    text += f"    - {tool.name}({params_str}): {tool.description}\n"
            nodes_desc.append(text)

        edges_desc = "\n".join([f"  {f} → {t}" for f, t in graph_info.edges if f not in ('__start__', 'START') and t not in ('__end__', 'END')])

        return f"""Generate send_info message schemas for a LangGraph multi-agent workflow.

SYSTEM: {graph_info.name}
DESCRIPTION: {graph_info.description}
TASK: {graph_info.task}

NODES:
{chr(10).join(nodes_desc)}

EDGES (flow):
{edges_desc}

OUTPUT FORMAT (YAML):
```yaml
system:
  name: "{graph_info.name}"
  description: "{graph_info.description}"
  task: "{graph_info.task}"
  framework: langgraph

agents:
  node_id:
    description: "Node description"
    allowed_actions:
      send_info:
        message_type_name:
          description: "What this message conveys"
          params:
            field_name:
              type: str|int|list|dict
```

RULES:
1. Use "agents" key (same as AG2 format for compatibility)
2. Only generate send_info schemas - tools will be added separately
3. For nodes WITH tools: design schemas to convey tool results
4. For nodes WITHOUT tools: design schemas based on their role
5. Message schemas should reflect what data flows along the edges
6. The "from" and "to" of send_info will be determined by edges at runtime
7. Use descriptive message_type names (e.g., selection_criteria, patient_data)

Generate the YAML config:"""

    def _validate_config(self, config: dict, graph_info: GraphInfo) -> bool:
        """Validate config has required structure"""
        if not config or "agents" not in config:
            return False

        # Check all nodes are present
        for node in graph_info.nodes:
            if node.node_id not in config["agents"]:
                # Allow missing nodes (will be added)
                pass

        return True

    def _attach_tools(self, config: dict, graph_info: GraphInfo) -> dict:
        """Attach tool definitions from graph_info"""
        for node in graph_info.nodes:
            if not node.tools:
                continue

            if node.node_id not in config.get("agents", {}):
                config.setdefault("agents", {})[node.node_id] = {
                    "description": node.description,
                    "allowed_actions": {}
                }

            allowed_actions = config["agents"][node.node_id].setdefault("allowed_actions", {})

            for tool in node.tools:
                tool_def = {
                    "type": "tool",
                    "description": tool.description,
                    "params": {}
                }

                for param_name in sorted(tool.params.keys()):
                    param_info = tool.params[param_name]
                    tool_def["params"][param_name] = {
                        "type": param_info.get("type", "str")
                    }

                if tool.return_schema:
                    tool_def["return_schema"] = tool.return_schema

                allowed_actions[tool.name] = tool_def

        return config

    def _extract_actions(self, config: dict, graph_info: GraphInfo) -> list[ActionDefinition]:
        """Extract ActionDefinitions for .sig file"""
        actions = []
        seen = set()

        # Extract tools
        for node in graph_info.nodes:
            for tool in node.tools:
                if tool.name in seen:
                    continue

                params = [("agent", "string")]
                for param_name in sorted(tool.params.keys()):
                    param_info = tool.params[param_name]
                    ptype = param_info.get("type", "string")
                    if ptype in ("str", "string"):
                        ptype = "string"
                    elif ptype in ("int", "integer"):
                        ptype = "int"
                    else:
                        ptype = "string"
                    params.append((param_name, ptype))

                actions.append(ActionDefinition(name=tool.name, params=params, is_tool=True))
                seen.add(tool.name)

        # Extract send_info schemas as send_X predicates
        for node_id, node_config in config.get("agents", {}).items():
            send_info = node_config.get("allowed_actions", {}).get("send_info", {})

            for message_type, schema in send_info.items():
                if not isinstance(schema, dict):
                    continue

                predicate_name = f"send_{message_type}"
                if predicate_name in seen:
                    continue

                # Build predicate: send_X(from, to, field1, field2, ...)
                params = [("from", "string"), ("to", "string")]

                schema_params = schema.get("params", schema.get("required_fields", {}))
                for field_name in sorted(schema_params.keys()):
                    field_spec = schema_params[field_name]
                    field_type = field_spec.get("type", "str") if isinstance(field_spec, dict) else field_spec

                    if field_type in ("str", "string"):
                        params.append((field_name, "string"))
                    elif field_type in ("int", "integer"):
                        params.append((field_name, "int"))
                    else:
                        params.append((field_name, "string"))

                actions.append(ActionDefinition(name=predicate_name, params=params))
                seen.add(predicate_name)

        # Add built-in task_complete
        if "task_complete" not in seen:
            actions.append(ActionDefinition(
                name="task_complete",
                params=[("agent", "string"), ("summary", "string")]
            ))

        return actions

    def _save_yaml(self, config: dict, path: Path):
        """Save config to YAML file"""
        with open(path, "w") as f:
            yaml.dump(config, f, default_flow_style=False, sort_keys=False)

    def _save_sig(
        self,
        actions: list[ActionDefinition],
        path: Path,
        config: dict,
        graph_info: GraphInfo
    ):
        """Save actions to .sig file with comments"""
        with open(path, "w") as f:
            f.write(f"# {graph_info.name} LangGraph MFOTL Signature\n")
            f.write("# Generated from graph structure and tools\n")
            f.write("# Compatible with AG2 policies\n")
            f.write("\n")

            # Tool predicates
            tool_actions = [a for a in actions if a.is_tool]
            if tool_actions:
                f.write("# Tool predicates\n")
                for action in tool_actions:
                    f.write(action.to_sig() + "\n")
                f.write("\n")

            # Send predicates (message types)
            send_actions = [a for a in actions if a.name.startswith("send_") and not a.is_tool]
            if send_actions:
                f.write("# Message predicates (send_info schemas)\n")
                for action in send_actions:
                    f.write(action.to_sig() + "\n")
                f.write("\n")

            # Built-in
            f.write("# Built-in predicates\n")
            f.write("task_complete(agent:string,summary:string)\n")
            f.write("\n")

            # LangGraph-specific flow tracking predicates
            f.write("# Flow tracking predicates (LangGraph-specific)\n")
            f.write("node_execute(node:string)\n")
            f.write("tool_result(agent:string,tool_name:string,result_summary:string)\n")
            f.write("edge_transition(from_node:string,to_node:string)\n")
            f.write("\n")

            # Information flow tracking predicates
            f.write("# Information flow tracking (complete capture)\n")
            f.write("state_read(node:string,field:string,value_summary:string)\n")
            f.write("state_write(node:string,field:string,value_summary:string)\n")
            f.write("message_received(node:string,message_type:string,from_node:string)\n")

    def _load_existing(self, yaml_path: Path, sig_path: Path) -> GenerationResult:
        """Load existing config"""
        with open(yaml_path) as f:
            config = yaml.safe_load(f)

        actions = []
        if sig_path.exists():
            with open(sig_path) as f:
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

        return GenerationResult(
            config=config,
            actions=actions,
            yaml_path=str(yaml_path),
            sig_path=str(sig_path)
        )
