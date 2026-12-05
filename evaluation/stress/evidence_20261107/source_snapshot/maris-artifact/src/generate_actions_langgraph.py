#!/usr/bin/env python3
"""
LangGraph Action Generator CLI

Generates YAML and SIG files for LangGraph use cases by:
1. Importing the use case module
2. Extracting node info and tools from the graph builder
3. Using LLM to generate send_info message schemas
4. Generating .sig file with predicates

Usage:
    uv run python src/generate_actions_langgraph.py --usecase hospitalgpt
    uv run python src/generate_actions_langgraph.py --usecase hospitalgpt --force
"""

import argparse
import importlib
import os
import sys

# Add project root to path
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)

from src.langgraph_action_generator import (
    LangGraphActionGenerator,
    GraphInfo,
    extract_graph_info,
    extract_from_formal_graph,
)


# Default LLM Configuration
LLM_CONFIG = {
    "model": os.environ.get("LLM_MODEL", "gpt-4o-mini"),
    "api_key": os.environ.get("OPENAI_API_KEY", ""),
}


def get_langgraph_use_case_info(use_case: str, directory: str = None) -> tuple[GraphInfo, dict, list]:
    """
    Import a LangGraph use case module and extract graph info from build_*_graph().

    Similar to AG2's create_agents() pattern - extracts everything from the built graph.

    Args:
        use_case: Name like "hospitalgpt" (without _langgraph suffix)
        directory: Optional directory name (defaults to usecase_{use_case}_langgraph)

    Returns:
        (graph_info, nodes_dict, tools_dict)
    """
    # Determine directory name
    if directory:
        dir_name = directory
    else:
        # Try with _langgraph suffix first, then without
        dir_name = f"usecase_{use_case}_langgraph"
        if not os.path.isdir(os.path.join(PROJECT_ROOT, dir_name)):
            dir_name = f"usecase_{use_case}"

    # Try different module patterns
    module_patterns = [
        f"{dir_name}.langgraph_{use_case}",
        f"{dir_name}.{use_case}",
        f"{dir_name}.langgraph_{use_case.replace('_langgraph', '')}",
    ]

    module = None
    for pattern in module_patterns:
        try:
            use_case_dir = os.path.join(PROJECT_ROOT, dir_name)
            if use_case_dir not in sys.path:
                sys.path.insert(0, use_case_dir)
            module = importlib.import_module(pattern)
            break
        except ModuleNotFoundError:
            continue

    if module is None:
        raise ImportError(f"Could not import use case module for '{use_case}' (tried dir: {dir_name})")

    # Find build_*_graph() function (like AG2's create_agents)
    build_func_names = [
        f"build_{use_case}_graph",
        f"build_{use_case.replace('_langgraph', '')}_graph",
        "build_graph",
    ]

    build_func = None
    func_name = None
    for name in build_func_names:
        if hasattr(module, name):
            build_func = getattr(module, name)
            func_name = name
            break

    if build_func is None:
        raise ImportError(
            f"Could not find build_*_graph() function in module.\n"
            f"  Tried: {build_func_names}\n"
            f"  Add a function like: def build_{use_case}_graph(llm_config, enforcer=None) -> tuple[CompiledGraph, FormalStateGraph]"
        )

    print(f"  Found {func_name}() - extracting from built graph...")

    # Need LLM config to build graph
    from src.llm_config import get_llm_config
    try:
        llm_config = get_llm_config("gpt-oss-120b")
    except:
        llm_config = {"model": "gpt-4", "api_key": "dummy"}

    # Build graph (without enforcer - we only need structure)
    compiled_graph, formal_graph = build_func(llm_config, enforcer=None)

    # Extract from formal graph
    task_desc = getattr(module, 'TASK_DESCRIPTION', '')
    system_name = getattr(module, 'SYSTEM_NAME', use_case)

    graph_info = extract_from_formal_graph(formal_graph, name=system_name, task=task_desc)
    return graph_info, {}, []


def main():
    parser = argparse.ArgumentParser(
        description="Generate YAML and SIG files for a LangGraph use case"
    )
    parser.add_argument(
        "--usecase",
        type=str,
        required=True,
        help="Name of the use case (e.g., 'hospitalgpt')"
    )
    parser.add_argument(
        "--dir",
        type=str,
        default=None,
        help="Directory name override (default: usecase_{usecase}_langgraph)"
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Force regenerate even if files exist"
    )
    parser.add_argument(
        "--nodes",
        type=str,
        help="JSON string of nodes: {\"node_id\": {\"description\": \"...\"}}"
    )
    parser.add_argument(
        "--edges",
        type=str,
        help="JSON string of edges: [[\"from\", \"to\"], ...]"
    )
    parser.add_argument(
        "--task",
        type=str,
        help="Task description"
    )
    args = parser.parse_args()

    use_case = args.usecase

    # Determine output directory
    if args.dir:
        dir_name = args.dir
    else:
        # Try _langgraph suffix first
        dir_name = f"usecase_{use_case}_langgraph"
        if not os.path.isdir(os.path.join(PROJECT_ROOT, dir_name)):
            dir_name = f"usecase_{use_case}"

    output_dir = os.path.join(PROJECT_ROOT, dir_name)

    print("=" * 60)
    print(f"LangGraph Action Generator - {use_case}")
    print("=" * 60)
    print()

    # Check output directory
    if not os.path.isdir(output_dir):
        print(f"Creating use case directory: {output_dir}")
        os.makedirs(output_dir, exist_ok=True)

    # Get graph info
    if args.nodes and args.edges:
        # Manual specification via CLI
        import json
        nodes = json.loads(args.nodes)
        edges = json.loads(args.edges)
        task = args.task or ""

        graph_info = extract_graph_info(
            nodes=nodes,
            tools={},
            edges=[tuple(e) for e in edges],
            name=use_case,
            task=task
        )
    else:
        # Try to import from module
        print(f"[Step 1] Importing use case module...")
        try:
            graph_info, nodes, tools = get_langgraph_use_case_info(use_case, dir_name)
            print(f"  ✓ Imported: {use_case} from {dir_name}")
            print(f"  ✓ Nodes: {[n.node_id for n in graph_info.nodes]}")
        except ImportError as e:
            print(f"  ERROR: {e}")
            print()
            print("To generate config manually, provide --nodes and --edges:")
            print('  --nodes \'{"epidemiologist": {"description": "..."}, ...}\'')
            print('  --edges \'[["epidemiologist", "data_analyst"], ...]\'')
            sys.exit(1)

    # Generate
    print()
    print(f"[Step 2] Generating config...")

    generator = LangGraphActionGenerator(llm_config=LLM_CONFIG)

    try:
        result = generator.generate(
            graph_info=graph_info,
            output_dir=output_dir,
            use_case_name=use_case.replace("_langgraph", ""),
            force=args.force
        )
    except Exception as e:
        print(f"  ERROR: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)

    # Summary
    print()
    print("=" * 60)
    print("Result")
    print("=" * 60)
    print()
    print(f"  YAML config: {result.yaml_path}")
    print(f"  Sig file:    {result.sig_path}")
    print(f"  Actions:     {len(result.actions)}")
    print()

    print("[Actions in .sig:]")
    for action in result.actions:
        print(f"  {action.to_sig()}")
    print()

    print("✓ Done")


if __name__ == "__main__":
    main()
