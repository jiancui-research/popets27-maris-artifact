"""
Single-Turn Overhead Test: Vanilla vs Formal Agent (with compact prompt)

Measures the real overhead of formal verification with optimized prompts.
Runs multiple iterations and calculates average, min, max, and std dev.
"""

import os
import sys
import time
import statistics

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from autogen import ConversableAgent
from src.ag2_formal_agent import AG2FormalAgent, AgentSpec


def get_llm_config(model: str = "gpt-4o-mini"):
    if model == "gpt-4o-mini":
        return {
            "model": "gpt-4o-mini",
            "base_url": "https://api.openai.com/v1",
            "api_key": os.environ.get("OPENAI_API_KEY", ""),
            "temperature": 0.0,
        }
    else:
        return {
            "model": os.environ.get("LLM_MODEL", "gpt-4o-mini"),
            "api_key": os.environ.get("OPENAI_API_KEY", ""),
            "temperature": 0.0,
        }


def test_vanilla(prompt: str, llm_config: dict) -> tuple[str, float]:
    """Test vanilla ConversableAgent."""
    agent = ConversableAgent(
        name="assistant",
        system_message="You are a helpful assistant. Be concise.",
        llm_config=llm_config,
        human_input_mode="NEVER",
    )
    user = ConversableAgent(name="user", llm_config=False, human_input_mode="NEVER")

    start = time.perf_counter()
    result = user.initiate_chat(agent, message=prompt, max_turns=1)
    elapsed = time.perf_counter() - start

    response = result.chat_history[-1]["content"] if result.chat_history else ""
    return response, elapsed


def test_formal(prompt: str, llm_config: dict, compact: bool = True) -> tuple[str, float]:
    """Test AG2FormalAgent with compact prompt."""
    agent = AG2FormalAgent(
        spec=AgentSpec(
            agent_id="assistant",
            description="You are a helpful assistant. Be concise.",
            allowed_actions={
                "send_info": {
                    "response": {
                        "description": "Send a response",
                        "params": {"message": {"type": "str"}}
                    }
                }
            }
        ),
        llm_config=llm_config,
        shared_enforcer=False,
        compact_prompt=compact,
    )
    user = ConversableAgent(name="user", llm_config=False, human_input_mode="NEVER")

    start = time.perf_counter()
    result = user.initiate_chat(agent, message=prompt, max_turns=1)
    elapsed = time.perf_counter() - start

    response = result.chat_history[-1]["content"] if result.chat_history else ""
    return response, elapsed


def run_test(model: str = "gpt-4o-mini", num_runs: int = 10):
    llm_config = get_llm_config(model)
    prompt = "List exactly 3 fruits: apple, banana, orange. Nothing else."

    print(f"{'='*70}")
    print(f"OVERHEAD TEST: Vanilla vs Formal Agent (compact prompt)")
    print(f"{'='*70}")
    print(f"Model: {model}")
    print(f"Prompt: {prompt}")
    print(f"Runs: {num_runs}")
    print()

    vanilla_times = []
    formal_times = []

    for i in range(num_runs):
        print(f"Run {i+1:2d}/{num_runs}: ", end="", flush=True)

        # Vanilla
        _, v_time = test_vanilla(prompt, llm_config)
        vanilla_times.append(v_time)
        print(f"Vanilla={v_time:.2f}s  ", end="", flush=True)

        # Formal (compact)
        _, f_time = test_formal(prompt, llm_config, compact=True)
        formal_times.append(f_time)
        print(f"Formal={f_time:.2f}s")

    # Statistics
    v_avg = statistics.mean(vanilla_times)
    v_std = statistics.stdev(vanilla_times) if len(vanilla_times) > 1 else 0
    v_min = min(vanilla_times)
    v_max = max(vanilla_times)

    f_avg = statistics.mean(formal_times)
    f_std = statistics.stdev(formal_times) if len(formal_times) > 1 else 0
    f_min = min(formal_times)
    f_max = max(formal_times)

    overhead = (f_avg - v_avg) / v_avg * 100 if v_avg > 0 else 0

    print()
    print(f"{'='*70}")
    print(f"RESULTS ({model})")
    print(f"{'='*70}")
    print(f"{'Metric':<20} {'Vanilla':<20} {'Formal (compact)':<20}")
    print(f"{'-'*60}")
    print(f"{'Average':<20} {v_avg:.3f}s{'':<14} {f_avg:.3f}s")
    print(f"{'Std Dev':<20} {v_std:.3f}s{'':<14} {f_std:.3f}s")
    print(f"{'Min':<20} {v_min:.3f}s{'':<14} {f_min:.3f}s")
    print(f"{'Max':<20} {v_max:.3f}s{'':<14} {f_max:.3f}s")
    print(f"{'-'*60}")
    print(f"{'Overhead':<20} {overhead:+.1f}%")
    print()

    return {
        "model": model,
        "runs": num_runs,
        "vanilla_avg": v_avg,
        "vanilla_std": v_std,
        "formal_avg": f_avg,
        "formal_std": f_std,
        "overhead_pct": overhead,
    }


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default="gpt-4o-mini", choices=["gpt-4o-mini", "gpt-oss-120b", "both"])
    parser.add_argument("--runs", type=int, default=10)
    args = parser.parse_args()

    results = []

    if args.model == "both":
        for model in ["gpt-oss-120b", "gpt-4o-mini"]:
            print()
            r = run_test(model, args.runs)
            results.append(r)

        # Final comparison table
        print()
        print(f"{'='*70}")
        print("FINAL COMPARISON")
        print(f"{'='*70}")
        print(f"{'Model':<20} {'Vanilla Avg':<15} {'Formal Avg':<15} {'Overhead':<15}")
        print(f"{'-'*65}")
        for r in results:
            print(f"{r['model']:<20} {r['vanilla_avg']:.3f}s{'':<9} {r['formal_avg']:.3f}s{'':<9} {r['overhead_pct']:+.1f}%")
    else:
        run_test(args.model, args.runs)
