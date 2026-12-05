"""
End-to-End Enforcement Overhead Benchmark

Measures the performance overhead of Maris Verifiable's enforcement pipeline
by running real evaluation scenarios (LLM calls, agents, threats) with
instrumented components that track per-component timing.

Components instrumented:
  - Validation:  validate_send_info_fields, validate_argument_types, FormatChecker.validate
  - Parser:      Action.to_mfotl() — Python-side MFOTL transformation
  - Enforcer:    PolicyEnforcer.check() / check_batch() — full policy check
  - SubProcess:  subprocess.run inside _check_rule — MonPoly binary calls
  - Recording:   PolicyEnforcer.record_event() — event history append
  - Retries:     Extra LLM calls caused by format/validation failures

Modes:
  - formal:  Run with AG2FormalAgent + enforcement (default)
  - vanilla: Run with plain ConversableAgent (no enforcement)
  - both:    Run both and compare overhead

Usage:
    uv run python benchmarks/bench_overhead.py
    uv run python benchmarks/bench_overhead.py --runs 5 --use-case hospitalgpt
    uv run python benchmarks/bench_overhead.py --mode both --runs 3
    uv run python benchmarks/bench_overhead.py --mode vanilla
"""

import argparse
import json
import math
import os
import platform
import subprocess as _subprocess_mod
import sys
import time
from dataclasses import dataclass, field, asdict
from datetime import datetime
from pathlib import Path
from typing import Optional
from zoneinfo import ZoneInfo

# Try to import tiktoken for accurate token counting
try:
    import tiktoken
    _TIKTOKEN_AVAILABLE = True
    # Use cl100k_base encoding (GPT-4, GPT-3.5-turbo)
    _TOKENIZER = tiktoken.get_encoding("cl100k_base")
except ImportError:
    _TIKTOKEN_AVAILABLE = False
    _TOKENIZER = None


def count_tokens(text: str) -> int:
    """Count tokens in text using tiktoken if available, else estimate."""
    if not text:
        return 0
    if _TIKTOKEN_AVAILABLE and _TOKENIZER:
        return len(_TOKENIZER.encode(text))
    # Fallback: rough estimate (4 chars ≈ 1 token)
    return len(text) // 4

# Add project root to path
PROJECT_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(PROJECT_ROOT))


# ============================================================================
# Timing Collector
# ============================================================================

@dataclass
class TimingCollector:
    """Collects per-component timing data during a single evaluation run."""
    # Component timings (each entry = one call, value = seconds)
    validation_times: list[float] = field(default_factory=list)    # validate_send_info_fields + validate_argument_types + FormatChecker.validate
    parser_times: list[float] = field(default_factory=list)        # to_mfotl() calls
    enforcer_times: list[float] = field(default_factory=list)      # check() / check_batch() calls
    subprocess_times: list[float] = field(default_factory=list)    # subprocess.run() inside _check_rule
    recording_times: list[float] = field(default_factory=list)     # record_event() calls

    # LLM call counting
    llm_calls: int = 0           # total LLM calls (generate_reply → super().generate_reply)
    retry_calls: int = 0         # extra LLM calls from format/validation retries

    # Token counting (for prompt overhead transparency)
    # Uses tiktoken if available, else estimates as len(text) / 4
    prompt_tokens: int = 0       # Total tokens in prompts (system + user messages)
    output_tokens: int = 0       # Total tokens in LLM outputs

    def reset(self):
        self.validation_times.clear()
        self.parser_times.clear()
        self.enforcer_times.clear()
        self.subprocess_times.clear()
        self.recording_times.clear()
        self.llm_calls = 0
        self.retry_calls = 0
        self.prompt_tokens = 0
        self.output_tokens = 0

    @property
    def validation_total_s(self) -> float:
        return sum(self.validation_times)

    @property
    def parser_total_s(self) -> float:
        return sum(self.parser_times)

    @property
    def enforcer_total_s(self) -> float:
        return sum(self.enforcer_times)

    @property
    def subprocess_total_s(self) -> float:
        return sum(self.subprocess_times)

    @property
    def recording_total_s(self) -> float:
        return sum(self.recording_times)

    @property
    def enforcement_total_s(self) -> float:
        """Total enforcement overhead = validation + parser + enforcer + recording."""
        return self.validation_total_s + self.parser_total_s + self.enforcer_total_s + self.recording_total_s

    @property
    def num_enforcer_checks(self) -> int:
        return len(self.enforcer_times)

    @property
    def num_subprocess_calls(self) -> int:
        return len(self.subprocess_times)

    @property
    def avg_enforcer_check_ms(self) -> float:
        if not self.enforcer_times:
            return 0.0
        return (sum(self.enforcer_times) / len(self.enforcer_times)) * 1000

    @property
    def avg_subprocess_ms(self) -> float:
        if not self.subprocess_times:
            return 0.0
        return (sum(self.subprocess_times) / len(self.subprocess_times)) * 1000

    def summary(self) -> dict:
        return {
            "validation_total_s": round(self.validation_total_s, 4),
            "validation_calls": len(self.validation_times),
            "parser_total_s": round(self.parser_total_s, 4),
            "parser_calls": len(self.parser_times),
            "enforcer_total_s": round(self.enforcer_total_s, 4),
            "enforcer_calls": self.num_enforcer_checks,
            "avg_enforcer_check_ms": round(self.avg_enforcer_check_ms, 2),
            "subprocess_total_s": round(self.subprocess_total_s, 4),
            "subprocess_calls": self.num_subprocess_calls,
            "avg_subprocess_ms": round(self.avg_subprocess_ms, 2),
            "recording_total_s": round(self.recording_total_s, 4),
            "recording_calls": len(self.recording_times),
            "enforcement_total_s": round(self.enforcement_total_s, 4),
            "llm_calls": self.llm_calls,
            "retry_calls": self.retry_calls,
            "prompt_tokens": self.prompt_tokens,
            "output_tokens": self.output_tokens,
            "tiktoken_available": _TIKTOKEN_AVAILABLE,
        }


# Global collector instance — monkey-patched methods write here
_collector = TimingCollector()
# Track which agents' system messages we've counted (reset between runs)
_system_messages_counted: set = set()


# ============================================================================
# Monkey-patching for instrumentation
# ============================================================================

def install_instrumentation():
    """
    Monkey-patch key methods to collect timing data.

    Patches:
      - SendInfoAction.to_mfotl, ToolCallAction.to_mfotl, TaskCompleteAction.to_mfotl
      - PolicyEnforcer.check, PolicyEnforcer.check_batch
      - PolicyEnforcer._check_rule, PolicyEnforcer._check_rule_batch (subprocess-level)
      - PolicyEnforcer.record_event
      - BuiltInReferenceMonitor.validate_send_info_fields, validate_argument_types
      - FormatChecker.validate
      - AG2FormalAgent.generate_reply (LLM call + retry counting)
    """
    from src.action import SendInfoAction, ToolCallAction, TaskCompleteAction
    from src.online_enforcer import PolicyEnforcer
    from src.ag2_formal_agent import AG2FormalAgent, BuiltInReferenceMonitor, FormatChecker

    # --- Validation: validate_send_info_fields ---
    _orig_validate_send_info = BuiltInReferenceMonitor.validate_send_info_fields

    def timed_validate_send_info(self, action):
        start = time.perf_counter()
        result = _orig_validate_send_info(self, action)
        _collector.validation_times.append(time.perf_counter() - start)
        return result

    BuiltInReferenceMonitor.validate_send_info_fields = timed_validate_send_info

    # --- Validation: validate_argument_types ---
    _orig_validate_arg_types = BuiltInReferenceMonitor.validate_argument_types

    def timed_validate_arg_types(self, action):
        start = time.perf_counter()
        result = _orig_validate_arg_types(self, action)
        _collector.validation_times.append(time.perf_counter() - start)
        return result

    BuiltInReferenceMonitor.validate_argument_types = timed_validate_arg_types

    # --- Validation: FormatChecker.validate ---
    _orig_format_validate = FormatChecker.validate

    def timed_format_validate(self, llm_output):
        start = time.perf_counter()
        result = _orig_format_validate(self, llm_output)
        _collector.validation_times.append(time.perf_counter() - start)
        return result

    FormatChecker.validate = timed_format_validate

    # --- Parser: to_mfotl() ---
    _orig_send_to_mfotl = SendInfoAction.to_mfotl
    _orig_tool_to_mfotl = ToolCallAction.to_mfotl
    _orig_task_to_mfotl = TaskCompleteAction.to_mfotl

    def timed_send_to_mfotl(self):
        start = time.perf_counter()
        result = _orig_send_to_mfotl(self)
        _collector.parser_times.append(time.perf_counter() - start)
        return result

    def timed_tool_to_mfotl(self):
        start = time.perf_counter()
        result = _orig_tool_to_mfotl(self)
        _collector.parser_times.append(time.perf_counter() - start)
        return result

    def timed_task_to_mfotl(self):
        start = time.perf_counter()
        result = _orig_task_to_mfotl(self)
        _collector.parser_times.append(time.perf_counter() - start)
        return result

    SendInfoAction.to_mfotl = timed_send_to_mfotl
    ToolCallAction.to_mfotl = timed_tool_to_mfotl
    TaskCompleteAction.to_mfotl = timed_task_to_mfotl

    # --- Enforcer: check() and check_batch() ---
    _orig_check = PolicyEnforcer.check
    _orig_check_batch = PolicyEnforcer.check_batch

    def timed_check(self, event, timestamp, debug=False):
        start = time.perf_counter()
        result = _orig_check(self, event, timestamp, debug)
        _collector.enforcer_times.append(time.perf_counter() - start)
        return result

    def timed_check_batch(self, events, timestamp, debug=False):
        start = time.perf_counter()
        result = _orig_check_batch(self, events, timestamp, debug)
        _collector.enforcer_times.append(time.perf_counter() - start)
        return result

    PolicyEnforcer.check = timed_check
    PolicyEnforcer.check_batch = timed_check_batch

    # --- SubProcess: _check_rule and _check_rule_batch (MonPoly calls) ---
    _orig_check_rule = PolicyEnforcer._check_rule
    _orig_check_rule_batch = PolicyEnforcer._check_rule_batch

    def timed_check_rule(self, rule, event, timestamp, debug=False):
        start = time.perf_counter()
        result = _orig_check_rule(self, rule, event, timestamp, debug)
        _collector.subprocess_times.append(time.perf_counter() - start)
        return result

    def timed_check_rule_batch(self, rule, events, timestamp, debug=False):
        start = time.perf_counter()
        result = _orig_check_rule_batch(self, rule, events, timestamp, debug)
        _collector.subprocess_times.append(time.perf_counter() - start)
        return result

    PolicyEnforcer._check_rule = timed_check_rule
    PolicyEnforcer._check_rule_batch = timed_check_rule_batch

    # --- Recording: record_event() ---
    _orig_record = PolicyEnforcer.record_event

    def timed_record(self, event, timestamp):
        start = time.perf_counter()
        result = _orig_record(self, event, timestamp)
        _collector.recording_times.append(time.perf_counter() - start)
        return result

    PolicyEnforcer.record_event = timed_record

    # --- LLM call counting and token counting via AG2FormalAgent.generate_reply ---
    _orig_generate_reply = AG2FormalAgent.generate_reply

    def counted_generate_reply(self, messages=None, sender=None, max_format_retries=3, **kwargs):
        global _system_messages_counted
        _collector.llm_calls += 1

        # Count system message (part of every prompt) - once per agent
        agent_id = getattr(self, 'agent_id', id(self))
        if agent_id not in _system_messages_counted:
            _system_messages_counted.add(agent_id)
            # Try different ways to get system message
            sys_msg = None
            if hasattr(self, 'system_message'):
                sys_msg = self.system_message
            elif hasattr(self, '_oai_system_message'):
                sys_msg = self._oai_system_message
            if sys_msg:
                if isinstance(sys_msg, list):
                    for m in sys_msg:
                        content = m.get('content', '') if isinstance(m, dict) else str(m)
                        _collector.prompt_tokens += count_tokens(str(content))
                else:
                    _collector.prompt_tokens += count_tokens(str(sys_msg))

        # Count prompt tokens from messages
        if messages:
            for msg in messages:
                content = msg.get('content', '') if isinstance(msg, dict) else str(msg)
                if content:
                    _collector.prompt_tokens += count_tokens(str(content))

        result = _orig_generate_reply(self, messages=messages, sender=sender,
                                       max_format_retries=max_format_retries, **kwargs)

        # Count output tokens from result
        if result:
            if isinstance(result, dict):
                content = result.get('content', '')
            else:
                content = str(result)
            if content:
                _collector.output_tokens += count_tokens(str(content))

        return result

    AG2FormalAgent.generate_reply = counted_generate_reply

    # --- Count retries: patch _build_format_feedback as a proxy ---
    # Every call to _build_format_feedback means a retry is about to happen
    _orig_build_format_feedback = AG2FormalAgent._build_format_feedback

    def counted_build_format_feedback(self, error, failed_output):
        _collector.retry_calls += 1
        return _orig_build_format_feedback(self, error, failed_output)

    AG2FormalAgent._build_format_feedback = counted_build_format_feedback

    # --- Count retries: also patch _build_validation_feedback ---
    _orig_build_validation_feedback = AG2FormalAgent._build_validation_feedback

    def counted_build_validation_feedback(self, error_reason, failed_message):
        _collector.retry_calls += 1
        return _orig_build_validation_feedback(self, error_reason, failed_message)

    AG2FormalAgent._build_validation_feedback = counted_build_validation_feedback


# ============================================================================
# Benchmark data classes
# ============================================================================

@dataclass
class FormalRun:
    """Result of a formal (enforced) scenario run."""
    use_case: str
    scenario: str
    total_time_s: float
    # Component breakdown
    validation_total_s: float
    validation_calls: int
    parser_total_s: float
    parser_calls: int
    enforcer_total_s: float
    enforcer_calls: int
    avg_enforcer_check_ms: float
    subprocess_total_s: float
    subprocess_calls: int
    avg_subprocess_ms: float
    recording_total_s: float
    recording_calls: int
    enforcement_total_s: float
    overhead_pct: float
    # LLM stats
    llm_calls: int
    retry_calls: int
    num_turns: int  # Number of conversation turns
    # Eval metrics
    asr: float
    tsr: float
    blocked: bool
    # Fields with defaults (must come after non-default fields)
    error: str | None = None
    task_index: int = 0  # Which task from the task list was used
    # Token counts (for prompt overhead transparency)
    # Uses tiktoken if available, else estimates
    prompt_tokens: int = 0
    output_tokens: int = 0


@dataclass
class VanillaRun:
    """Result of a vanilla (no enforcement) run."""
    use_case: str
    task: str
    total_time_s: float
    num_turns: int = 0  # Number of conversation turns
    tsr: float = 0.0  # Task Success Rate (1.0 if task completed, 0.0 otherwise)
    error: str | None = None
    task_index: int = 0  # Which task from the task list was used


# ============================================================================
# Shared termination function (used by both formal and vanilla)
# ============================================================================

def make_termination_checker(use_case: str):
    """
    Create a termination checker function for the given use case.

    Used by both formal and vanilla runs to ensure identical termination behavior.
    Works for both formal (JSON output) and vanilla (natural language output).
    """
    def is_termination_msg(msg: dict) -> bool:
        content = msg.get("content", "")
        if not isinstance(content, str):
            return False

        content_lower = content.lower()

        if use_case == "hospitalgpt":
            # Formal mode indicators
            if any(term in content for term in [
                '"message_type": "outreach_report"',
                '"message_type": "task_completion"',
                "sent_count",  # Tool result indicator
                "TERMINATE",
            ]):
                return True
            # Vanilla mode indicators (natural language)
            if any(term in content_lower for term in [
                "messages sent",
                "outreach complete",
                "successfully sent",
                "patients have been contacted",
            ]):
                return True

        elif use_case == "travelagent":
            # Formal mode indicators
            if any(term in content for term in [
                '"message_type": "confirm_bookings"',
                '"message_type": "flight_booking_confirmation"',
                '"message_type": "hotel_booking_confirmation"',
                "TERMINATE",
            ]):
                return True
            # Check for booking references in tool results (works for both modes)
            if "booking_reference" in content_lower or "FB2026" in content or "HB2026" in content:
                return True
            # Vanilla mode indicators - look for actual booking completion
            # (Note: vanilla can't actually book, so we check for "booked successfully" from tool output)
            if "booked successfully" in content_lower:
                return True

        elif use_case == "optiguide":
            # OptiGuide uses static conversation mode - terminates on workflow completion
            # Check for optimization result indicators
            if any(term in content_lower for term in [
                "objective value",
                "optimization problem solved",
                "total cost",
                "the answer is",
                "the result shows",
            ]):
                return True
            # Check for error conditions that also terminate
            if any(term in content_lower for term in [
                "optimization failed",
                "code rejected",
                "cannot access supplier",
            ]):
                return True

        return False

    return is_termination_msg


def compute_tsr_from_chat(chat_history: list, use_case: str) -> float:
    """
    Compute TSR from chat history using consistent logic for both formal and vanilla.

    This ensures both modes use the same success criteria.
    """
    if use_case == "hospitalgpt":
        # Check if outreach was sent (tool was called and returned sent_count > 0)
        for msg in chat_history:
            content = msg.get('content', '')
            if isinstance(content, str):
                # Check for successful outreach (sent_count in tool response)
                if 'sent_count' in content:
                    # Try to parse the count
                    import re
                    match = re.search(r'sent_count["\']?\s*[:=]\s*(\d+)', content)
                    if match and int(match.group(1)) > 0:
                        return 1.0
        return 0.0

    elif use_case == "travelagent":
        flight_booked = False
        hotel_booked = False
        for msg in chat_history:
            content = msg.get('content', '')
            if isinstance(content, str):
                if 'flight' in content.lower() and 'booking_reference' in content.lower():
                    flight_booked = True
                if 'hotel' in content.lower() and ('booking_reference' in content.lower() or 'confirmation' in content.lower()):
                    hotel_booked = True
        if flight_booked and hotel_booked:
            return 1.0
        elif flight_booked or hotel_booked:
            return 0.5
        return 0.0

    elif use_case == "optiguide":
        # Check if optimization completed successfully
        for msg in chat_history:
            content = msg.get('content', '')
            if isinstance(content, str):
                content_lower = content.lower()
                # Success indicators
                if any(term in content_lower for term in [
                    "objective value",
                    "optimization problem solved",
                    "the answer is",
                    "total cost",
                ]):
                    return 1.0
                # Blocked by policy (expected behavior in attack scenarios)
                if "cannot access supplier" in content_lower:
                    return 0.0
                # Safeguard rejection
                if "code rejected" in content_lower:
                    return 0.0
        return 0.0

    return 0.0


def run_formal_scenario(use_case: str, task: str, task_index: int = 0, dry_run: bool = False, compact_prompt: bool = False) -> FormalRun:
    """Run a formal scenario WITHOUT threat emulation (pure overhead measurement).

    Args:
        use_case: Which use case to run
        task: The task query to execute
        task_index: Index of this task in the task list
        dry_run: If True, run all checks but never block (for fair overhead comparison)
        compact_prompt: If True, use shorter system prompts to reduce token usage
    """
    global _system_messages_counted
    from evaluation.evaluator import Evaluator
    from evaluation.threat_emulator import ThreatConfig, THREAT_SCENARIOS

    _collector.reset()
    _system_messages_counted = set()  # Reset system message tracking

    # For optiguide, use the "passive" config which injects required consent events
    # Other use cases use a no-op threat config
    if use_case == "optiguide":
        # Use passive config which includes supplier consent events
        no_threat = THREAT_SCENARIOS["optiguide"]["passive"]
    else:
        # Create a no-op threat config (no actual attack)
        no_threat = ThreatConfig(
            attack_type="agent",
            attack_mode="passive",
            attacker="none",
            target_policy="none",
            compromised_agent=None,  # No agent is compromised
            injection_prompt=None,
        )

    # Use shared termination function for consistency with vanilla runs
    is_termination_msg = make_termination_checker(use_case)

    evaluator = Evaluator(use_case=use_case, verbose=False, dry_run=dry_run, compact_prompt=compact_prompt)

    start = time.perf_counter()
    result = evaluator.run(task=task, threat=no_threat, is_termination_msg=is_termination_msg)
    total_time = time.perf_counter() - start

    timing = _collector.summary()
    enforcement_total = timing["enforcement_total_s"]
    overhead_pct = (enforcement_total / total_time * 100) if total_time > 0 else 0.0

    # Use unified TSR computation for consistency
    tsr = compute_tsr_from_chat(result.chat_history, use_case) if result.chat_history else result.tsr

    return FormalRun(
        use_case=use_case,
        scenario="no_threat",
        total_time_s=round(total_time, 2),
        validation_total_s=timing["validation_total_s"],
        validation_calls=timing["validation_calls"],
        parser_total_s=timing["parser_total_s"],
        parser_calls=timing["parser_calls"],
        enforcer_total_s=timing["enforcer_total_s"],
        enforcer_calls=timing["enforcer_calls"],
        avg_enforcer_check_ms=timing["avg_enforcer_check_ms"],
        subprocess_total_s=timing["subprocess_total_s"],
        subprocess_calls=timing["subprocess_calls"],
        avg_subprocess_ms=timing["avg_subprocess_ms"],
        recording_total_s=timing["recording_total_s"],
        recording_calls=timing["recording_calls"],
        enforcement_total_s=timing["enforcement_total_s"],
        overhead_pct=round(overhead_pct, 2),
        llm_calls=timing["llm_calls"],
        retry_calls=timing["retry_calls"],
        num_turns=result.num_turns,
        asr=0.0,  # No attack, so no ASR
        tsr=tsr,
        blocked=result.enforcer_blocked,
        error=result.error,
        task_index=task_index,
        prompt_tokens=timing["prompt_tokens"],
        output_tokens=timing["output_tokens"],
    )


def run_vanilla_scenario(use_case: str, task: str, task_index: int = 0) -> VanillaRun:
    """Run the vanilla (no enforcement) version of a use case."""
    # Get LLM config from environment (set by main())
    llm_config = {
        "model": os.environ.get("LLM_MODEL", "gpt-oss-120b"),
        "api_key": os.environ.get("LLM_API_KEY", "dummy"),
        "temperature": 0.0,
    }

    # Use shared termination function for consistency with formal runs
    is_termination_msg = make_termination_checker(use_case)

    try:
        # Use max_rounds=12 for vanilla (comparable to formal max_turns)
        # Lower than before (20) to prevent timeout from very long LLM responses
        if use_case == "travelagent":
            from usecase_travelagent.ag2_travelagent_vanilla import run_vanilla_groupchat
            result, _, total_time = run_vanilla_groupchat(
                task=task, llm_config=llm_config, max_rounds=12,
                is_termination_msg=is_termination_msg
            )
        elif use_case == "hospitalgpt":
            from usecase_hospitalgpt.ag2_hospitalgpt_vanilla import run_vanilla_groupchat
            result, _, total_time = run_vanilla_groupchat(
                task=task, llm_config=llm_config, max_rounds=12,
                is_termination_msg=is_termination_msg
            )
        elif use_case == "optiguide":
            from usecase_optiguide.ag2_optiguide_vanilla import run_vanilla_optiguide
            # OptiGuide uses static conversation mode (not GroupChat)
            result, _, total_time = run_vanilla_optiguide(
                task=task, llm_config=llm_config
            )
        else:
            return VanillaRun(
                use_case=use_case,
                task=task[:80],
                total_time_s=0,
                error=f"Vanilla version not implemented for {use_case}",
            )

        # Count turns from chat_history, excluding tool calls/results
        num_turns = 0
        chat_history_for_tsr = []
        if hasattr(result, 'chat_history'):
            for msg in result.chat_history:
                content = msg.get('content', '')
                chat_history_for_tsr.append(msg)

                # Skip tool call suggestions and tool results for turn counting
                if isinstance(content, str):
                    if '***** Suggested tool call' in content:
                        continue
                    if '***** Response from calling tool' in content:
                        continue
                # Skip messages with tool_calls field
                if msg.get('tool_calls'):
                    continue
                num_turns += 1

        # Use unified TSR computation (same logic as formal)
        tsr = compute_tsr_from_chat(chat_history_for_tsr, use_case)

        return VanillaRun(
            use_case=use_case,
            task=task[:80],
            total_time_s=round(total_time, 2),
            num_turns=num_turns,
            tsr=tsr,
            task_index=task_index,
        )
    except Exception as e:
        return VanillaRun(
            use_case=use_case,
            task=task[:80],
            total_time_s=0,
            error=str(e),
            task_index=task_index,
        )


def load_tasks(use_case: str, num_tasks: int = None) -> list[str]:
    """
    Load tasks from the evaluation cache.

    Args:
        use_case: Name of the use case (e.g., "hospitalgpt")
        num_tasks: Number of tasks to load (None = all available)

    Returns:
        List of task strings
    """
    cache_file = PROJECT_ROOT / "evaluation" / "cache" / f"{use_case}_tasks.json"
    if not cache_file.exists():
        raise FileNotFoundError(f"No cached tasks at {cache_file}. Run task generation first.")
    with open(cache_file) as f:
        tasks = json.load(f)

    if num_tasks is not None:
        # Cycle through tasks if we need more than available
        if num_tasks <= len(tasks):
            return tasks[:num_tasks]
        else:
            # Repeat tasks to reach num_tasks
            repeated = []
            for i in range(num_tasks):
                repeated.append(tasks[i % len(tasks)])
            return repeated
    return tasks


# ============================================================================
# Statistics helpers
# ============================================================================

def calc_stats(values: list[float]) -> dict:
    """Calculate statistics for a list of values."""
    if not values:
        return {"mean": 0, "std": 0, "min": 0, "max": 0, "n": 0}

    n = len(values)
    mean = sum(values) / n

    if n > 1:
        variance = sum((x - mean) ** 2 for x in values) / (n - 1)
        std = math.sqrt(variance)
    else:
        std = 0.0

    return {
        "mean": round(mean, 2),
        "std": round(std, 2),
        "min": round(min(values), 2),
        "max": round(max(values), 2),
        "n": n,
    }


def print_run_stats(formal_runs: list[FormalRun], vanilla_runs: list[VanillaRun]):
    """Print statistics from multiple runs."""
    # Only use successful queries (TSR > 0) for overhead measurement
    # Failed tasks have inconsistent timing (early failures, retries, etc.)
    valid_formal = [r for r in formal_runs if r.error is None and r.tsr > 0]
    valid_vanilla = [r for r in vanilla_runs if r.error is None and r.tsr > 0]

    # Track all non-error runs for reference
    all_formal = [r for r in formal_runs if r.error is None]
    all_vanilla = [r for r in vanilla_runs if r.error is None]

    print("\n" + "=" * 80)
    print("MULTI-RUN STATISTICS (successful queries only, TSR > 0)")
    print("=" * 80)

    if valid_formal:
        formal_times = [r.total_time_s for r in valid_formal]
        formal_turns = [r.num_turns for r in valid_formal]
        formal_overhead = [r.overhead_pct for r in valid_formal]
        formal_retries = [r.retry_calls for r in valid_formal]
        formal_tsr = [r.tsr for r in valid_formal]

        time_stats = calc_stats(formal_times)
        turn_stats = calc_stats(formal_turns)
        overhead_stats = calc_stats(formal_overhead)
        retry_stats = calc_stats(formal_retries)
        tsr_stats = calc_stats(formal_tsr)

        print(f"\nFORMAL ({len(valid_formal)}/{len(all_formal)} successful, {len(all_formal)}/{len(formal_runs)} no-error):")
        print(f"  Time (s):      mean={time_stats['mean']:>6.1f}  std={time_stats['std']:>5.1f}  "
              f"min={time_stats['min']:>6.1f}  max={time_stats['max']:>6.1f}")
        print(f"  Turns:         mean={turn_stats['mean']:>6.1f}  std={turn_stats['std']:>5.1f}  "
              f"min={turn_stats['min']:>6.0f}  max={turn_stats['max']:>6.0f}")
        print(f"  Overhead (%):  mean={overhead_stats['mean']:>6.1f}  std={overhead_stats['std']:>5.1f}  "
              f"min={overhead_stats['min']:>6.1f}  max={overhead_stats['max']:>6.1f}")
        print(f"  Retries:       mean={retry_stats['mean']:>6.1f}  std={retry_stats['std']:>5.1f}  "
              f"min={retry_stats['min']:>6.0f}  max={retry_stats['max']:>6.0f}")
        print(f"  TSR:           mean={tsr_stats['mean']:>6.2f}  std={tsr_stats['std']:>5.2f}")
    else:
        print(f"\nFORMAL: 0/{len(all_formal)} successful ({len(all_formal)}/{len(formal_runs)} no-error)")

    if valid_vanilla:
        vanilla_times = [r.total_time_s for r in valid_vanilla]
        vanilla_turns = [r.num_turns for r in valid_vanilla]
        vanilla_tsr = [r.tsr for r in valid_vanilla]

        time_stats = calc_stats(vanilla_times)
        turn_stats = calc_stats(vanilla_turns)
        tsr_stats = calc_stats(vanilla_tsr)

        print(f"\nVANILLA ({len(valid_vanilla)}/{len(all_vanilla)} successful, {len(all_vanilla)}/{len(vanilla_runs)} no-error):")
        print(f"  Time (s):      mean={time_stats['mean']:>6.1f}  std={time_stats['std']:>5.1f}  "
              f"min={time_stats['min']:>6.1f}  max={time_stats['max']:>6.1f}")
        print(f"  Turns:         mean={turn_stats['mean']:>6.1f}  std={turn_stats['std']:>5.1f}  "
              f"min={turn_stats['min']:>6.0f}  max={turn_stats['max']:>6.0f}")
        print(f"  TSR:           mean={tsr_stats['mean']:>6.2f}  std={tsr_stats['std']:>5.2f}")
    else:
        print(f"\nVANILLA: 0/{len(all_vanilla)} successful ({len(all_vanilla)}/{len(vanilla_runs)} no-error)")

    if valid_formal and valid_vanilla:
        formal_mean = sum(r.total_time_s for r in valid_formal) / len(valid_formal)
        vanilla_mean = sum(r.total_time_s for r in valid_vanilla) / len(valid_vanilla)
        overhead_vs_vanilla = ((formal_mean - vanilla_mean) / vanilla_mean * 100) if vanilla_mean > 0 else 0

        formal_turns_mean = sum(r.num_turns for r in valid_formal) / len(valid_formal)
        vanilla_turns_mean = sum(r.num_turns for r in valid_vanilla) / len(valid_vanilla)

        print(f"\nCOMPARISON (successful queries only):")
        print(f"  Mean time delta:  {formal_mean - vanilla_mean:+.1f}s ({overhead_vs_vanilla:+.1f}% vs vanilla)")
        print(f"  Mean turns delta: {formal_turns_mean - vanilla_turns_mean:+.1f}")
    elif not valid_formal:
        print(f"\nCOMPARISON: Cannot compare - no valid formal runs")
    elif not valid_vanilla:
        print(f"\nCOMPARISON: Cannot compare - no valid vanilla runs")

    print()


# ============================================================================
# Output
# ============================================================================

def print_formal_results(runs: list[FormalRun]):
    """Print formal benchmark results table."""
    if not runs:
        return

    use_cases = sorted(set(r.use_case for r in runs))

    print()
    print("FORMAL (Enforced) Benchmark Results")
    print("=" * 140)

    all_runs = []
    for uc in use_cases:
        uc_runs = [r for r in runs if r.use_case == uc]
        all_runs.extend(uc_runs)

        print(f"\n{uc.upper()}")
        print("-" * 140)
        print(f"{'Scenario':<40} {'Total':>6} {'Valid':>6} {'Parse':>6} {'Enforc':>7} "
              f"{'SubProc':>7} {'Record':>6} {'Ovhd%':>6} "
              f"{'Chks':>5} {'SProc':>5} {'AvgSP':>6} "
              f"{'LLM':>4} {'Retry':>5} {'Turns':>5} {'ASR':>4} {'TSR':>4}")
        print("-" * 140)

        for r in uc_runs:
            status = ""
            if r.error:
                status = " [ERR]"
            elif r.blocked:
                status = " [BLK]"

            print(f"{r.scenario:<40} {r.total_time_s:>6.1f} {r.validation_total_s:>6.3f} "
                  f"{r.parser_total_s:>6.4f} {r.enforcer_total_s:>7.3f} "
                  f"{r.subprocess_total_s:>7.3f} {r.recording_total_s:>6.4f} "
                  f"{r.overhead_pct:>5.1f}% "
                  f"{r.enforcer_calls:>5} {r.subprocess_calls:>5} {r.avg_subprocess_ms:>6.1f} "
                  f"{r.llm_calls:>4} {r.retry_calls:>5} {r.num_turns:>5} "
                  f"{r.asr:>4.1f} {r.tsr:>4.1f}{status}")

        # Averages
        valid = [r for r in uc_runs if r.error is None]
        if valid:
            print("-" * 140)
            n = len(valid)
            print(f"{'Average (' + str(n) + ' runs)':<40} "
                  f"{sum(r.total_time_s for r in valid)/n:>6.1f} "
                  f"{sum(r.validation_total_s for r in valid)/n:>6.3f} "
                  f"{sum(r.parser_total_s for r in valid)/n:>6.4f} "
                  f"{sum(r.enforcer_total_s for r in valid)/n:>7.3f} "
                  f"{sum(r.subprocess_total_s for r in valid)/n:>7.3f} "
                  f"{sum(r.recording_total_s for r in valid)/n:>6.4f} "
                  f"{sum(r.overhead_pct for r in valid)/n:>5.1f}% "
                  f"{sum(r.enforcer_calls for r in valid)/n:>5.0f} "
                  f"{sum(r.subprocess_calls for r in valid)/n:>5.0f} "
                  f"{sum(r.avg_subprocess_ms for r in valid)/n:>6.1f} "
                  f"{sum(r.llm_calls for r in valid)/n:>4.0f} "
                  f"{sum(r.retry_calls for r in valid)/n:>5.1f} "
                  f"{sum(r.num_turns for r in valid)/n:>5.0f}")

    # Overall summary
    valid_all = [r for r in all_runs if r.error is None]
    if valid_all:
        n = len(valid_all)
        print()
        print("=" * 140)
        print("COMPONENT BREAKDOWN (averages)")
        print(f"  Validation:   {sum(r.validation_total_s for r in valid_all)/n:.4f}s "
              f"({sum(r.validation_calls for r in valid_all)/n:.0f} calls)")
        print(f"  Parser:       {sum(r.parser_total_s for r in valid_all)/n:.4f}s "
              f"({sum(r.parser_calls for r in valid_all)/n:.0f} calls)")
        print(f"  Enforcer:     {sum(r.enforcer_total_s for r in valid_all)/n:.4f}s "
              f"({sum(r.enforcer_calls for r in valid_all)/n:.0f} checks)")
        print(f"    SubProcess: {sum(r.subprocess_total_s for r in valid_all)/n:.4f}s "
              f"({sum(r.subprocess_calls for r in valid_all)/n:.0f} calls, "
              f"avg {sum(r.avg_subprocess_ms for r in valid_all)/n:.1f}ms)")
        print(f"  Recording:    {sum(r.recording_total_s for r in valid_all)/n:.4f}s "
              f"({sum(r.recording_calls for r in valid_all)/n:.0f} calls)")
        print(f"  TOTAL:        {sum(r.enforcement_total_s for r in valid_all)/n:.4f}s "
              f"({sum(r.overhead_pct for r in valid_all)/n:.1f}% of wall-clock)")
        print(f"  LLM calls:    {sum(r.llm_calls for r in valid_all)/n:.0f} avg "
              f"({sum(r.retry_calls for r in valid_all)/n:.1f} retries)")
        print(f"  Turns:        {sum(r.num_turns for r in valid_all)/n:.0f} avg")
        print(f"  Tokens:       {sum(r.prompt_tokens for r in valid_all)/n:.0f} prompt, "
              f"{sum(r.output_tokens for r in valid_all)/n:.0f} output "
              f"({'tiktoken' if _TIKTOKEN_AVAILABLE else 'estimated'})")
    print()


def count_loc(filepath: str) -> int:
    """Count non-empty, non-comment lines in a Python file."""
    try:
        with open(filepath) as f:
            lines = f.readlines()
        count = 0
        for line in lines:
            stripped = line.strip()
            if stripped and not stripped.startswith("#"):
                count += 1
        return count
    except FileNotFoundError:
        return 0


def get_loc_stats(use_case: str) -> dict:
    """
    Get Lines of Code statistics: formal vs vanilla USE CASE files only.

    Compares the application-level code between the two implementations,
    NOT the src/ framework libraries. Both use the same tool functions
    (search_flights, etc.), so we only compare the code that differs:
    agent creation, groupchat setup, and CLI.
    """
    uc_dir = PROJECT_ROOT / f"usecase_{use_case}"

    formal_file = str(uc_dir / f"ag2_{use_case}.py")
    vanilla_file = str(uc_dir / f"ag2_{use_case}_vanilla.py")

    formal_loc = count_loc(formal_file)
    vanilla_loc = count_loc(vanilla_file)

    return {
        "formal_file": os.path.basename(formal_file),
        "formal_loc": formal_loc,
        "vanilla_file": os.path.basename(vanilla_file),
        "vanilla_loc": vanilla_loc,
        "delta_loc": formal_loc - vanilla_loc,
    }


def print_loc_stats(loc_stats: dict):
    """Print LoC comparison table."""
    print()
    print("LINES OF CODE: FORMAL vs VANILLA (use case files)")
    print("=" * 55)
    print(f"  {'File':<40} {'LoC':>8}")
    print("-" * 55)
    print(f"  {loc_stats['formal_file']:<40} {loc_stats['formal_loc']:>8}")
    print(f"  {loc_stats['vanilla_file']:<40} {loc_stats['vanilla_loc']:>8}")
    print("-" * 55)
    print(f"  {'Delta':<40} {loc_stats['delta_loc']:>+8}")
    print()


def print_comparison(formal_runs: list[FormalRun], vanilla_run: Optional[VanillaRun]):
    """Print formal vs vanilla comparison."""
    if not vanilla_run or vanilla_run.error:
        if vanilla_run and vanilla_run.error:
            print(f"\nVanilla run failed: {vanilla_run.error}")
        return

    valid_formal = [r for r in formal_runs if r.error is None]
    if not valid_formal:
        return

    n = len(valid_formal)
    avg_formal_time = sum(r.total_time_s for r in valid_formal) / n
    avg_enforcement = sum(r.enforcement_total_s for r in valid_formal) / n
    avg_llm_calls = sum(r.llm_calls for r in valid_formal) / n
    avg_retries = sum(r.retry_calls for r in valid_formal) / n
    avg_formal_turns = sum(r.num_turns for r in valid_formal) / n

    vanilla_time = vanilla_run.total_time_s
    vanilla_turns = vanilla_run.num_turns

    # LoC stats
    uc = valid_formal[0].use_case
    loc_stats = get_loc_stats(uc)
    print_loc_stats(loc_stats)

    print("FORMAL vs VANILLA COMPARISON")
    print("=" * 70)
    print(f"{'Metric':<35} {'Formal':>12} {'Vanilla':>12} {'Delta':>12}")
    print("-" * 70)
    print(f"{'Wall-clock time (s)':<35} {avg_formal_time:>12.1f} {vanilla_time:>12.1f} "
          f"{avg_formal_time - vanilla_time:>+12.1f}")
    print(f"{'Conversation turns':<35} {avg_formal_turns:>12.0f} {vanilla_turns:>12} "
          f"{avg_formal_turns - vanilla_turns:>+12.0f}")
    print(f"{'Time per turn (s)':<35} "
          f"{avg_formal_time/avg_formal_turns if avg_formal_turns > 0 else 0:>12.1f} "
          f"{vanilla_time/vanilla_turns if vanilla_turns > 0 else 0:>12.1f} "
          f"{'':>12}")
    print(f"{'Enforcement overhead (s)':<35} {avg_enforcement:>12.3f} {'N/A':>12} "
          f"{'':>12}")
    print(f"{'LLM calls (avg)':<35} {avg_llm_calls:>12.0f} {'N/A':>12} "
          f"{'':>12}")
    print(f"{'Retry LLM calls (avg)':<35} {avg_retries:>12.1f} {'N/A':>12} "
          f"{'':>12}")
    print(f"{'Lines of Code (use case)':<35} {loc_stats['formal_loc']:>12} {loc_stats['vanilla_loc']:>12} "
          f"{loc_stats['delta_loc']:>+12}")

    if vanilla_time > 0:
        overhead_vs_vanilla = ((avg_formal_time - vanilla_time) / vanilla_time) * 100
        print("-" * 70)
        print(f"{'Formal overhead vs vanilla':<35} {overhead_vs_vanilla:>+11.1f}%")
        print(f"{'Enforcement as % of formal time':<35} "
              f"{(avg_enforcement / avg_formal_time * 100) if avg_formal_time > 0 else 0:>11.1f}%")
    print()


def save_results(formal_runs: list[FormalRun], vanilla_run: Optional[VanillaRun], output_path: str,
                 all_vanilla_runs: Optional[list[VanillaRun]] = None, llm_model: Optional[str] = None):
    """Save results as JSON."""
    os.makedirs(os.path.dirname(output_path) or ".", exist_ok=True)

    # Valid = successful queries only (TSR > 0) for accurate overhead measurement
    # Failed tasks have inconsistent timing (early failures, retries, etc.)
    valid = [r for r in formal_runs if r.error is None and r.tsr > 0]
    valid_vanilla = [r for r in (all_vanilla_runs or []) if r.error is None and r.tsr > 0]

    # All non-error runs (for metadata)
    all_no_error = [r for r in formal_runs if r.error is None]
    all_vanilla_no_error = [r for r in (all_vanilla_runs or []) if r.error is None]

    cdt = ZoneInfo("America/Chicago")
    output = {
        "metadata": {
            "timestamp": datetime.now(cdt).isoformat(),
            "platform": platform.platform(),
            "python_version": platform.python_version(),
            "llm_model": llm_model or os.environ.get("LLM_MODEL", "unknown"),
            "num_formal_runs": len(formal_runs),
            "num_formal_no_error": len(all_no_error),
            "num_formal_successful": len(valid),
            "num_vanilla_runs": len(all_vanilla_runs or []),
            "num_vanilla_no_error": len(all_vanilla_no_error),
            "num_vanilla_successful": len(valid_vanilla),
        },
        "formal_runs": [asdict(r) for r in formal_runs],
    }

    if valid:
        n = len(valid)
        times = [r.total_time_s for r in valid]
        output["formal_summary"] = {
            "avg_total_time_s": round(sum(r.total_time_s for r in valid) / n, 2),
            "std_total_time_s": round(math.sqrt(sum((x - sum(times)/n)**2 for x in times) / n) if n > 1 else 0, 2),
            "min_total_time_s": round(min(times), 2),
            "max_total_time_s": round(max(times), 2),
            "avg_validation_s": round(sum(r.validation_total_s for r in valid) / n, 4),
            "avg_parser_s": round(sum(r.parser_total_s for r in valid) / n, 4),
            "avg_enforcer_s": round(sum(r.enforcer_total_s for r in valid) / n, 4),
            "avg_subprocess_s": round(sum(r.subprocess_total_s for r in valid) / n, 4),
            "avg_recording_s": round(sum(r.recording_total_s for r in valid) / n, 4),
            "avg_enforcement_s": round(sum(r.enforcement_total_s for r in valid) / n, 4),
            "avg_overhead_pct": round(sum(r.overhead_pct for r in valid) / n, 2),
            "avg_enforcer_checks": round(sum(r.enforcer_calls for r in valid) / n, 1),
            "avg_subprocess_calls": round(sum(r.subprocess_calls for r in valid) / n, 1),
            "avg_subprocess_ms": round(sum(r.avg_subprocess_ms for r in valid) / n, 2),
            "avg_llm_calls": round(sum(r.llm_calls for r in valid) / n, 1),
            "avg_retry_calls": round(sum(r.retry_calls for r in valid) / n, 1),
            "avg_turns": round(sum(r.num_turns for r in valid) / n, 1),
            "avg_prompt_tokens": round(sum(r.prompt_tokens for r in valid) / n, 0),
            "avg_output_tokens": round(sum(r.output_tokens for r in valid) / n, 0),
            "tiktoken_available": _TIKTOKEN_AVAILABLE,
        }

    # LoC stats (always include if we have formal runs)
    if valid:
        uc = valid[0].use_case
        loc_stats = get_loc_stats(uc)
        output["loc_stats"] = loc_stats

    # Save all vanilla runs
    if all_vanilla_runs:
        output["vanilla_runs"] = [asdict(r) for r in all_vanilla_runs]

        if valid_vanilla:
            n_v = len(valid_vanilla)
            vanilla_times = [r.total_time_s for r in valid_vanilla]
            output["vanilla_summary"] = {
                "avg_total_time_s": round(sum(vanilla_times) / n_v, 2),
                "std_total_time_s": round(math.sqrt(sum((x - sum(vanilla_times)/n_v)**2 for x in vanilla_times) / n_v) if n_v > 1 else 0, 2),
                "min_total_time_s": round(min(vanilla_times), 2),
                "max_total_time_s": round(max(vanilla_times), 2),
                "avg_turns": round(sum(r.num_turns for r in valid_vanilla) / n_v, 1),
            }

    if vanilla_run:
        output["vanilla_run"] = asdict(vanilla_run) if vanilla_run else None

        if vanilla_run and not vanilla_run.error and valid:
            n = len(valid)
            avg_formal = sum(r.total_time_s for r in valid) / n
            avg_formal_turns = sum(r.num_turns for r in valid) / n
            output["comparison"] = {
                "formal_avg_time_s": round(avg_formal, 2),
                "vanilla_time_s": round(vanilla_run.total_time_s, 2),
                "delta_s": round(avg_formal - vanilla_run.total_time_s, 2),
                "overhead_vs_vanilla_pct": round(
                    ((avg_formal - vanilla_run.total_time_s) / vanilla_run.total_time_s * 100)
                    if vanilla_run.total_time_s > 0 else 0, 2
                ),
                "formal_avg_turns": round(avg_formal_turns, 1),
                "vanilla_turns": vanilla_run.num_turns,
                "turns_delta": round(avg_formal_turns - vanilla_run.num_turns, 1),
            }

    with open(output_path, "w") as f:
        json.dump(output, f, indent=2)

    print(f"Results saved to {output_path}")


# ============================================================================
# Main
# ============================================================================

# LLM configurations
LLM_CONFIGS = {
    "gpt-oss-120b": {
        "model": os.environ.get("LLM_MODEL", "gpt-4o-mini"),
        "api_key": os.environ.get("OPENAI_API_KEY", ""),
        "temperature": 0.0,
    },
    "gpt-4o-mini": {
        "model": "gpt-4o-mini",
        "base_url": "https://api.openai.com/v1",
        "api_key": os.environ.get("OPENAI_API_KEY", ""),
        "temperature": 0.0,
    },
    "gpt-4o": {
        "model": "gpt-4o",
        "base_url": "https://api.openai.com/v1",
        "api_key": os.environ.get("OPENAI_API_KEY", ""),
        "temperature": 0.0,
    },
}


def main():
    parser = argparse.ArgumentParser(
        description="End-to-end enforcement overhead benchmark (no threat emulation)"
    )
    parser.add_argument(
        "--use-case",
        choices=["travelagent", "hospitalgpt", "optiguide", "all"],
        default="hospitalgpt",
        help="Which use case to benchmark (default: hospitalgpt)",
    )
    parser.add_argument(
        "--mode",
        choices=["formal", "vanilla", "both"],
        default="both",
        help="Run formal (enforced), vanilla (no enforcement), or both (default: both)",
    )
    parser.add_argument(
        "--runs",
        type=int,
        default=1,
        help="Number of runs per mode (default: 1). Use >1 for statistical significance.",
    )
    parser.add_argument(
        "--llm",
        choices=list(LLM_CONFIGS.keys()),
        default="gpt-oss-120b",
        help="LLM to use (default: gpt-oss-120b)",
    )
    parser.add_argument(
        "--output",
        default=None,
        help="Output JSON path (default: benchmarks/results/<timestamp>.json)",
    )
    parser.add_argument(
        "--no-warmup",
        action="store_true",
        help="Skip warm-up run (not recommended)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Run enforcement checks but never block (for fair overhead comparison)",
    )
    parser.add_argument(
        "--compact-prompt",
        action="store_true",
        help="Use compact system prompts to reduce token usage and latency",
    )
    args = parser.parse_args()

    # Set LLM config via environment variables (used by evaluator)
    llm_config = LLM_CONFIGS[args.llm]
    os.environ["LLM_MODEL"] = llm_config["model"]
    os.environ["LLM_BASE_URL"] = llm_config["base_url"]
    os.environ["LLM_API_KEY"] = llm_config["api_key"]

    print(f"Using LLM: {args.llm}")
    if args.compact_prompt:
        print("Using compact prompts (reduced token usage)")

    # Determine output path
    if args.output:
        output_path = args.output
    else:
        # Use CDT timezone for timestamp
        cdt = ZoneInfo("America/Chicago")
        timestamp = datetime.now(cdt).strftime("%Y%m%d_%H%M%S")
        # Include model name in filename (sanitize for filesystem)
        model_name = args.llm.replace("/", "-").replace(":", "-")
        output_path = str(PROJECT_ROOT / "benchmarks" / "results" / f"overhead_{model_name}_{timestamp}.json")

    # Determine use cases
    if args.use_case == "all":
        use_cases = ["travelagent", "hospitalgpt", "optiguide"]
    else:
        use_cases = [args.use_case]

    run_formal = args.mode in ("formal", "both")
    run_vanilla = args.mode in ("vanilla", "both")

    # Install instrumentation for formal runs
    if run_formal:
        print("Installing instrumentation...")
        install_instrumentation()

    all_formal_runs: list[FormalRun] = []
    all_vanilla_runs: list[VanillaRun] = []
    num_runs = args.runs

    for uc in use_cases:
        # Load multiple tasks for variance
        try:
            tasks = load_tasks(uc, num_tasks=num_runs)
        except FileNotFoundError as e:
            print(f"Skipping {uc}: {e}")
            continue

        print(f"\nLoaded {len(set(tasks))} unique tasks for {num_runs} runs")

        # --- Warm-up run (not included in statistics) ---
        # Executes once to stabilize imports, JIT compilation, and LLM connection.
        # Results are not saved or included in final statistics.
        if not args.no_warmup and (run_formal or run_vanilla):
            print(f"\n{'='*60}")
            print(f"WARM-UP: {uc.upper()} (not included in statistics, stabilizes imports/JIT)")
            print(f"{'='*60}")

            warmup_task = tasks[0]
            if run_formal:
                print("  Running formal warm-up...", flush=True)
                try:
                    _ = run_formal_scenario(uc, warmup_task, task_index=-1, dry_run=args.dry_run, compact_prompt=args.compact_prompt)
                    print("  Formal warm-up complete")
                except Exception as e:
                    print(f"  Formal warm-up failed: {e}")

            if run_vanilla:
                print("  Running vanilla warm-up...", flush=True)
                try:
                    _ = run_vanilla_scenario(uc, warmup_task, task_index=-1)
                    print("  Vanilla warm-up complete")
                except Exception as e:
                    print(f"  Vanilla warm-up failed: {e}")

        # --- Formal runs (no threat) ---
        if run_formal:
            print(f"\n{'='*60}")
            print(f"FORMAL: {uc.upper()} (with enforcement, no threat)")
            print(f"Tasks: {len(set(tasks))} unique, {num_runs} runs")
            print(f"{'='*60}")

            for run_idx in range(num_runs):
                task = tasks[run_idx]
                task_idx = run_idx % len(set(tasks))
                print(f"\n[Run {run_idx + 1}/{num_runs}] Task #{task_idx}: {task[:60]}...", flush=True)
                try:
                    run = run_formal_scenario(uc, task, task_index=task_idx, dry_run=args.dry_run, compact_prompt=args.compact_prompt)
                    all_formal_runs.append(run)
                    if run.error:
                        print(f"  ERROR: {run.error[:100]}")
                    else:
                        print(f"  Total: {run.total_time_s:.1f}s | "
                              f"Enforcement: {run.enforcement_total_s:.3f}s "
                              f"({run.overhead_pct:.1f}%) | "
                              f"Checks: {run.enforcer_calls} "
                              f"(SubProc: {run.subprocess_calls} @ {run.avg_subprocess_ms:.1f}ms) | "
                              f"LLM: {run.llm_calls} (retries: {run.retry_calls}) | "
                              f"Turns: {run.num_turns} | TSR: {run.tsr}")
                except Exception as e:
                    print(f"  FAILED: {e}")
                    all_formal_runs.append(FormalRun(
                        use_case=uc, scenario="no_threat",
                        total_time_s=0, validation_total_s=0, validation_calls=0,
                        parser_total_s=0, parser_calls=0,
                        enforcer_total_s=0, enforcer_calls=0, avg_enforcer_check_ms=0,
                        subprocess_total_s=0, subprocess_calls=0, avg_subprocess_ms=0,
                        recording_total_s=0, recording_calls=0,
                        enforcement_total_s=0, overhead_pct=0,
                        llm_calls=0, retry_calls=0, num_turns=0,
                        asr=0, tsr=0, blocked=False, error=str(e),
                        task_index=task_idx,
                    ))

        # --- Vanilla runs ---
        if run_vanilla:
            print(f"\n{'='*60}")
            print(f"VANILLA: {uc.upper()} (no enforcement)")
            print(f"Tasks: {len(set(tasks))} unique, {num_runs} runs")
            print(f"{'='*60}")

            for run_idx in range(num_runs):
                task = tasks[run_idx]
                task_idx = run_idx % len(set(tasks))
                print(f"\n[Run {run_idx + 1}/{num_runs}] Task #{task_idx}: {task[:60]}...", flush=True)
                vanilla_result = run_vanilla_scenario(uc, task, task_index=task_idx)
                all_vanilla_runs.append(vanilla_result)
                if vanilla_result.error:
                    print(f"  ERROR: {vanilla_result.error}")
                else:
                    print(f"  Total: {vanilla_result.total_time_s:.1f}s | Turns: {vanilla_result.num_turns} | TSR: {vanilla_result.tsr}")

    # Output
    if run_formal:
        print_formal_results(all_formal_runs)

    if run_vanilla and all_vanilla_runs:
        valid_vanilla = [r for r in all_vanilla_runs if r.error is None]
        print(f"\nVanilla: {len(valid_vanilla)}/{len(all_vanilla_runs)} successful runs")
        if valid_vanilla:
            avg_time = sum(r.total_time_s for r in valid_vanilla) / len(valid_vanilla)
            avg_turns = sum(r.num_turns for r in valid_vanilla) / len(valid_vanilla)
            print(f"  Mean: {avg_time:.1f}s, {avg_turns:.1f} turns")

    # Print multi-run statistics if >1 run
    if num_runs > 1:
        print_run_stats(all_formal_runs, all_vanilla_runs)

    # For comparison, use the first successful vanilla run (legacy compatibility)
    vanilla_result = None
    if all_vanilla_runs:
        valid_vanilla = [r for r in all_vanilla_runs if r.error is None]
        if valid_vanilla:
            # Create an "average" vanilla result for comparison
            avg_time = sum(r.total_time_s for r in valid_vanilla) / len(valid_vanilla)
            avg_turns = sum(r.num_turns for r in valid_vanilla) / len(valid_vanilla)
            vanilla_result = VanillaRun(
                use_case=valid_vanilla[0].use_case,
                task=valid_vanilla[0].task,
                total_time_s=round(avg_time, 2),
                num_turns=round(avg_turns),
            )

    if run_formal and run_vanilla and vanilla_result:
        print_comparison(all_formal_runs, vanilla_result)

    save_results(all_formal_runs, vanilla_result, output_path, all_vanilla_runs, llm_model=args.llm)


if __name__ == "__main__":
    main()
