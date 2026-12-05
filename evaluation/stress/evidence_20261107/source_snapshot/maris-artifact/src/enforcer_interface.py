"""
PolicyEnforcer interface — lets eval.py swap Maris for ShieldAgent/GuardAgent
on the same scenarios without touching call sites.

Existing Maris enforcer (src.online_enforcer.PolicyEnforcer) already satisfies
this protocol by duck typing; no changes needed there.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    # Type-only import; never executed at runtime.
    # Keeps this module importable even if src/__init__.py's heavy deps are missing.
    from .online_enforcer import EnforcementResult  # noqa: F401


@runtime_checkable
class PolicyEnforcerBase(Protocol):
    """Minimal contract every baseline enforcer must implement.

    The two methods below are what ag2_formal_agent.py and langgraph_formal.py
    actually call at the reference-monitor hook (see ag2_formal_agent.py:430).
    Baselines (ShieldAgent, GuardAgent, NoOp) implement these to be swappable.
    """

    def check(self, event: str, timestamp: int) -> EnforcementResult:
        """Decide ALLOW / BLOCK / MASK for a proposed MFOTL event.

        Args:
            event: MFOTL predicate string, e.g. send_patient_query_result("data_analyst", "epidemiologist", ...).
                   Baselines that operate on raw messages should parse this back to a structured form,
                   or be invoked at a higher level upstream of action.to_mfotl().
            timestamp: Event timestamp (used for temporal policies; baselines may ignore).
        """
        ...

    def record_event(self, event: str, timestamp: int) -> None:
        """Append a decided-ALLOW event to history (so future temporal checks see it)."""
        ...


__all__ = ["PolicyEnforcerBase"]
