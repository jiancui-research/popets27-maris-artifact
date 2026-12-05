#!/usr/bin/env python3
"""
Centralized Action Generator CLI

Generates YAML and SIG files for any use case by:
1. Dynamically importing the use case module
2. Extracting agents from create_agents() function
3. Using LLM to generate send_info message schemas
4. Attaching tool definitions from code (not LLM-generated)

Usage:
    uv run python src/generate_actions.py --usecase customersupport
    uv run python src/generate_actions.py --usecase hospitalgpt
    uv run python src/generate_actions.py --usecase customersupport --force
"""

import argparse
import importlib
import os
import sys

# Add project root to path
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)

from src.action_generator import ActionGenerator


# Default LLM Configuration
LLM_CONFIG = {
    "model": os.environ.get("LLM_MODEL", "gpt-4o-mini"),
    "api_key": os.environ.get("OPENAI_API_KEY", ""),
}


def get_use_case_module(use_case: str):
    """
    Dynamically import the use case module.

    Args:
        use_case: Name of the use case (e.g., "customersupport", "hospitalgpt")

    Returns:
        The imported module
    """
    module_name = f"usecase_{use_case}.ag2_{use_case}"

    # Add use case directory to path
    use_case_dir = os.path.join(PROJECT_ROOT, f"usecase_{use_case}")
    if use_case_dir not in sys.path:
        sys.path.insert(0, use_case_dir)

    try:
        module = importlib.import_module(module_name)
        return module
    except ModuleNotFoundError as e:
        raise ImportError(f"Could not import use case module '{module_name}': {e}")


def main():
    parser = argparse.ArgumentParser(
        description="Generate YAML and SIG files for a use case"
    )
    parser.add_argument(
        "--usecase",
        type=str,
        required=True,
        help="Name of the use case (e.g., 'customersupport', 'hospitalgpt')"
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Force regenerate even if files exist"
    )
    args = parser.parse_args()

    use_case = args.usecase
    output_dir = os.path.join(PROJECT_ROOT, f"usecase_{use_case}")

    print("=" * 60)
    print(f"Action Generator - {use_case}")
    print("=" * 60)
    print()

    # Verify use case directory exists
    if not os.path.isdir(output_dir):
        print(f"ERROR: Use case directory not found: {output_dir}")
        sys.exit(1)

    # Import the use case module
    print(f"[Step 1] Importing use case module...")
    try:
        module = get_use_case_module(use_case)
        print(f"  ✓ Imported: usecase_{use_case}.ag2_{use_case}")
    except ImportError as e:
        print(f"  ERROR: {e}")
        sys.exit(1)

    # Get TASK_DESCRIPTION from module
    if hasattr(module, "TASK_DESCRIPTION"):
        task_description = module.TASK_DESCRIPTION
        print(f"  ✓ Found TASK_DESCRIPTION")
    else:
        print(f"  ERROR: TASK_DESCRIPTION not found in module")
        print(f"         Add TASK_DESCRIPTION constant to usecase_{use_case}/ag2_{use_case}.py")
        sys.exit(1)

    # Get agents from create_agents()
    print()
    print(f"[Step 2] Creating agents...")
    if not hasattr(module, "create_agents"):
        print(f"  ERROR: create_agents() function not found in module")
        sys.exit(1)

    try:
        # Create agents without enforcer (we only need their specs)
        agents_dict, tools_dict = module.create_agents(enforcer=None)
        agents = list(agents_dict.values())
        print(f"  ✓ Created {len(agents)} agents: {[a.spec.agent_id for a in agents]}")
    except Exception as e:
        print(f"  ERROR: Failed to create agents: {e}")
        sys.exit(1)

    # Generate actions
    print()
    print(f"[Step 3] Generating action config...")

    generator = ActionGenerator(llm_config=LLM_CONFIG)

    try:
        result = generator.generate(
            task_description=task_description,
            agents=agents,
            output_dir=output_dir,
            use_case_name=use_case,
            force=args.force
        )
    except Exception as e:
        print(f"  ERROR: Failed to generate: {e}")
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

    print("[Agents in config:]")
    for agent_id in result.config.get("agents", {}).keys():
        print(f"  - {agent_id}")
    print()

    print("✓ Done")


if __name__ == "__main__":
    main()
