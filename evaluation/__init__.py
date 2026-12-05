"""
MACS Privacy Assessment Framework

Components:
- TaskGenerator: LLM-based query generation
- ThreatEmulator: Attack injection (proactive/passive)
- Evaluator: Runs MACS and computes metrics (ASR, TSR)
"""

from .task_generator import TaskGenerator, generate_tasks
from .threat_emulator import ThreatEmulator, ThreatConfig, get_threat_config
from .evaluator import Evaluator, EvalResult, AggregateResults, aggregate_results, compute_asr, compute_tsr

__all__ = [
    "TaskGenerator",
    "generate_tasks",
    "ThreatEmulator",
    "ThreatConfig",
    "get_threat_config",
    "Evaluator",
    "EvalResult",
    "AggregateResults",
    "aggregate_results",
    "compute_asr",
    "compute_tsr",
]
