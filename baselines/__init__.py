"""
Competitive baselines for the Maris evaluation.

Each baseline implements PolicyEnforcerBase (src.enforcer_interface) so eval.py
can swap them in/out via --enforcer {maris,shieldagent,guardagent,noop}.

Status:
  noop         — done (1-liner; allows everything; used for "vanilla MACS" runs).
  guardagent   — done (lite LLM-classifier adapter; baselines/guardagent/README.md).
  shieldagent  — done for HospitalGPT PR#1 (ASPM-based, see baselines/shieldagent/README.md);
                 stubs/abstain for other PRs.
"""
from .noop.enforcer import NoOpEnforcer

__all__ = ["NoOpEnforcer"]
