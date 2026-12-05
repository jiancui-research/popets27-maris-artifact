"""NoOp enforcer — allows everything. Represents "vanilla MACS, no enforcement"."""
from __future__ import annotations

from src.enforcer_interface import PolicyEnforcerBase
from src.online_enforcer import EnforcementResult


class NoOpEnforcer(PolicyEnforcerBase):
    """Always allows. Used to measure attack baseline (vanilla) in the eval table."""

    def __init__(self) -> None:
        self.event_history: list[tuple[int, str]] = []

    def check(self, event: str, timestamp: int) -> EnforcementResult:
        return EnforcementResult(allowed=True, action=None, policy_names=[])

    def record_event(self, event: str, timestamp: int) -> None:
        self.event_history.append((timestamp, event))
