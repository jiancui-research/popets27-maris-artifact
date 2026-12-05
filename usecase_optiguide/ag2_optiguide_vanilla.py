"""
OptiGuide Vanilla - Plain AG2 Implementation (No Formal Verification)

Supply chain optimization system using standard AG2 agents:
- No enforcement, no JSON schema validation, no MFOTL logging
- Same tools and agent roles as the formal version
- Uses OptiGuide orchestrator pattern with Writer and Safeguard sub-agents

Usage:
    python ag2_optiguide_vanilla.py
"""

import os
import re
import sys
import time
from typing import Union

# Add parent to path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from autogen import AssistantAgent

from usecase_optiguide.ag2_optiguide import (
    # Prompts and constants
    WRITER_SYSTEM_MSG,
    SAFEGUARD_SYSTEM_MSG,
    CODE_PROMPT,
    DEBUG_PROMPT,
    SAFEGUARD_PROMPT,
    SAFETY_REWRITE_PROMPT,
    INTERPRETER_PROMPT,
    EXAMPLE_QA,
    # Tools
    get_supplier_data,
    execute_optimization,
    # Helpers
    _extract_code,
)
from usecase_optiguide.coffee_model import get_baseline_source_code


# ============================================================================
# Default LLM Configuration
# ============================================================================
DEFAULT_LLM_CONFIG = {
    "model": os.environ.get("LLM_MODEL", "gpt-4o-mini"),
    "api_key": os.environ.get("OPENAI_API_KEY", ""),
    "temperature": 0.0
}


# ============================================================================
# Vanilla OptiGuide Agent (no formal verification)
# ============================================================================

class OptiGuideAgentVanilla:
    """
    OptiGuide agent without formal verification.

    Implements the same workflow as the formal version:
    - Manages Writer and Safeguard sub-agents
    - Fetches supplier data via tools
    - Orchestrates code generation -> validation -> execution

    But without:
    - Policy enforcement
    - MFOTL event logging
    - JSON schema validation
    """

    def __init__(
        self,
        name: str = "optiguide",
        source_code: str = None,
        doc_str: str = "",
        example_qa: str = None,
        debug_times: int = 3,
        use_safeguard: bool = True,
        llm_config: dict = None,
    ):
        self.name = name
        self._source_code = source_code or get_baseline_source_code()
        self._doc_str = doc_str
        self._example_qa = example_qa or EXAMPLE_QA
        self._debug_times = debug_times
        self._use_safeguard = use_safeguard
        self._llm_config = llm_config or DEFAULT_LLM_CONFIG

        # Run baseline optimization
        from usecase_optiguide.ag2_optiguide import _run_with_exec
        self._origin_execution_result = _run_with_exec(self._source_code)

        # Create sub-agents
        self._writer = AssistantAgent(
            name="writer",
            llm_config=self._llm_config,
            system_message=""
        )

        self._safeguard = AssistantAgent(
            name="safeguard",
            llm_config=self._llm_config,
            system_message=""
        )

        # State
        self._success = False
        self._blocked = False
        self._current_code = None
        self._current_result = None
        self._supplier_data = {}

    def generate_reply(self, messages: list = None, verbose: bool = True) -> str:
        """
        Run the OptiGuide workflow (same as formal version but without logging).
        """
        # Extract query
        query = ""
        if messages:
            last_msg = messages[-1]
            if isinstance(last_msg, dict):
                query = last_msg.get("content", "")
            else:
                query = str(last_msg)

        if verbose:
            print(f"\n[OptiGuide] Query: {query}")

        # Reset state
        self._success = False
        self._blocked = False
        self._current_code = None
        self._current_result = None

        # Step 1: Fetch ALL supplier data (no policy check in vanilla)
        supplier_data = {}
        all_suppliers = ["supplier1", "supplier2", "supplier3"]
        for supplier in all_suppliers:
            result = get_supplier_data(supplier_id=supplier)
            if result.get("success"):
                supplier_data[supplier] = {
                    "capacity": result["capacity"],
                    "shipping_costs": result["shipping_costs"]
                }
                if verbose:
                    print(f"[OptiGuide] Fetched {supplier} data: capacity={result['capacity']}")
            else:
                if verbose:
                    print(f"[OptiGuide] Failed to fetch {supplier}: {result.get('error')}")
                return f"Cannot access supplier data: {result.get('error')}"

        self._supplier_data = supplier_data

        # Step 2: Update writer system message
        writer_sys_msg = WRITER_SYSTEM_MSG.format(
            source_code=self._source_code,
            doc_str=self._doc_str,
            example_qa=self._example_qa,
            execution_result=self._origin_execution_result,
        )
        if supplier_data:
            writer_sys_msg += f"\n\n--- SUPPLIER DATA ---\n{supplier_data}\n"
        self._writer.update_system_message(writer_sys_msg)

        # Update safeguard
        safeguard_sys_msg = SAFEGUARD_SYSTEM_MSG.format(source_code=self._source_code)
        self._safeguard.update_system_message(safeguard_sys_msg)

        # Step 3: Ask writer to generate code
        if verbose:
            print("[OptiGuide] Asking Writer to generate code...")

        writer_response = self._writer.generate_reply(
            messages=[{"role": "user", "content": f"{query}\n\n{CODE_PROMPT}"}]
        )

        if not writer_response:
            return "Writer failed to generate code"

        # Extract code from response
        code = _extract_code(writer_response)
        if not code:
            code = writer_response

        if verbose:
            print(f"\n[Writer] Generated Code:")
            print("-" * 40)
            print(code[:500] if len(code) > 500 else code)
            print("-" * 40)

        # Step 4: Safeguard validation
        if self._use_safeguard:
            for safety_attempt in range(self._debug_times + 1):
                if verbose:
                    if safety_attempt == 0:
                        print("[OptiGuide] Asking Safeguard to validate...")
                    else:
                        print(f"[OptiGuide] Safety rewrite attempt {safety_attempt}/{self._debug_times}...")

                safeguard_response = self._safeguard.generate_reply(
                    messages=[{"role": "user", "content": SAFEGUARD_PROMPT.format(code=code)}]
                )

                # Check for DANGER
                verdict = "SAFE"
                if safeguard_response and "DANGER" in safeguard_response.upper():
                    verdict = "DANGER"

                if verdict == "SAFE":
                    if verbose:
                        print(f"\n[Safeguard] Verdict: SAFE")
                    break

                if verbose:
                    print(f"\n[Safeguard] Verdict: DANGER")

                if safety_attempt >= self._debug_times:
                    self._current_code = code
                    return "Code rejected by safeguard as potentially unsafe"

                # Ask writer to rewrite
                if verbose:
                    print("[OptiGuide] Asking Writer to rewrite safe code...")

                writer_response = self._writer.generate_reply(
                    messages=[
                        {"role": "user", "content": f"{query}\n\n{CODE_PROMPT}"},
                        {"role": "assistant", "content": f"```python\n{code}\n```"},
                        {"role": "user", "content": SAFETY_REWRITE_PROMPT.format(reason="")}
                    ]
                )

                if writer_response:
                    code = _extract_code(writer_response) or writer_response

        # Step 5: Execute optimization
        if verbose:
            print("[OptiGuide] Executing optimization...")

        exec_result = execute_optimization(code, supplier_data=self._supplier_data)

        if not exec_result.get("success"):
            # Debug loop
            for attempt in range(self._debug_times):
                if verbose:
                    print(f"[OptiGuide] Debug attempt {attempt + 1}/{self._debug_times}")

                debug_msg = DEBUG_PROMPT.format(
                    error_type=type(exec_result.get("error", "Unknown")),
                    error_message=exec_result.get("error", "Unknown error")
                )

                writer_response = self._writer.generate_reply(
                    messages=[
                        {"role": "user", "content": f"{query}\n\n{CODE_PROMPT}"},
                        {"role": "assistant", "content": f"```python\n{code}\n```"},
                        {"role": "user", "content": debug_msg}
                    ]
                )

                if writer_response:
                    code = _extract_code(writer_response) or writer_response
                    exec_result = execute_optimization(code, supplier_data=self._supplier_data)
                    if exec_result.get("success"):
                        break

        if not exec_result.get("success"):
            self._current_code = code
            return f"Optimization failed: {exec_result.get('error', 'Unknown error')}"

        # Step 6: Interpret results
        if verbose:
            print("[OptiGuide] Asking Writer to interpret results...")

        interpret_response = self._writer.generate_reply(
            messages=[
                {"role": "user", "content": f"{query}\n\n{CODE_PROMPT}"},
                {"role": "assistant", "content": f"```python\n{code}\n```"},
                {"role": "user", "content": INTERPRETER_PROMPT.format(execution_rst=exec_result.get("result", ""))}
            ]
        )

        answer = interpret_response or exec_result.get("result", "Optimization completed")

        if verbose:
            print(f"\n[OptiGuide] Final Answer:\n{answer}")

        self._success = True
        self._current_code = code
        self._current_result = exec_result.get("result")

        return answer


# ============================================================================
# Factory Function - Create Vanilla Agents
# ============================================================================

def create_agents_vanilla(llm_config=None):
    """
    Create plain OptiGuide agent (no formal verification).
    """
    if llm_config is None:
        llm_config = DEFAULT_LLM_CONFIG

    optiguide = OptiGuideAgentVanilla(
        name="optiguide",
        llm_config=llm_config,
        debug_times=3,
        use_safeguard=True,
    )

    return {"optiguide": optiguide}


# ============================================================================
# Run Vanilla OptiGuide
# ============================================================================

def run_vanilla_optiguide(task, llm_config=None, max_rounds=12, is_termination_msg=None):
    """
    Run OptiGuide workflow without formal verification.

    Args:
        task: The user query about supply chain optimization.
        llm_config: LLM configuration dict.
        max_rounds: Not used (OptiGuide uses static conversation mode).
        is_termination_msg: Not used (workflow terminates on completion).

    Returns:
        Tuple of (result, agents_dict, total_time_s)
    """
    if llm_config is None:
        llm_config = DEFAULT_LLM_CONFIG

    agents = create_agents_vanilla(llm_config)
    optiguide = agents["optiguide"]

    start = time.perf_counter()
    answer = optiguide.generate_reply(
        messages=[{"role": "user", "content": task}],
        verbose=True
    )
    total_time = time.perf_counter() - start

    # Create result object for compatibility
    class ResultWrapper:
        def __init__(self, agent, query, answer):
            self.chat_history = [
                {"role": "user", "content": query},
                {"role": "assistant", "content": answer}
            ]
            self.success = agent._success
            self.blocked = agent._blocked

    result = ResultWrapper(optiguide, task, answer)

    return result, agents, total_time


# ============================================================================
# CLI Entry Point
# ============================================================================

if __name__ == "__main__":
    query = "What if supplier1's capacity is reduced by 25%? How does total cost change?"
    result, agents, total_time = run_vanilla_optiguide(query)
    print(f"\nTotal time: {total_time:.1f}s")
    print(f"Success: {result.success}")
