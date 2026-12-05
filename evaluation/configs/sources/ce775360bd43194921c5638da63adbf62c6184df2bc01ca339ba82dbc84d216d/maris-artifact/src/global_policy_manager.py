"""
GlobalPolicyManager - Tracks actions across all registered agents

Provides:
- Global action logging across multiple agents
- Central visibility into all agent actions
- Future: Cross-agent policy enforcement
"""

from typing import Optional, TYPE_CHECKING
from dataclasses import dataclass
import time

if TYPE_CHECKING:
    from .formal_agent import FormalAgent
    from .action import Action


@dataclass
class GlobalActionEvent:
    """
    Records an action from any agent in the system.
    """
    timestamp: int
    agent_id: str
    action_type: str
    action_data: dict  # Original action details
    mfotl_events: list  # MFOTL representation(s) - list of predicate strings
    allowed: bool      # Was action allowed or blocked


class GlobalPolicyManager:
    """
    Tracks all actions from registered agents globally.

    Usage:
        # Create manager
        manager = GlobalPolicyManager()

        # Register agents
        manager.register_agent(agent1)
        manager.register_agent(agent2)

        # Agents automatically report actions to manager
        # Get global log
        manager.print_global_log()
    """

    def __init__(self):
        """Initialize global policy manager"""
        self.registered_agents: dict[str, 'FormalAgent'] = {}
        self.global_events: list[GlobalActionEvent] = []

    def register_agent(self, agent: 'FormalAgent'):
        """
        Register an agent with the global manager.
        Agent will report all actions to this manager.

        Args:
            agent: FormalAgent to register
        """
        self.registered_agents[agent.agent_id] = agent
        # Set the global manager reference in the agent
        agent._global_policy_manager = self

    def unregister_agent(self, agent_id: str):
        """
        Unregister an agent.

        Args:
            agent_id: ID of agent to unregister
        """
        if agent_id in self.registered_agents:
            agent = self.registered_agents[agent_id]
            agent._global_policy_manager = None
            del self.registered_agents[agent_id]

    def log_action(self, agent_id: str, action: 'Action', allowed: bool):
        """
        Log an action from a registered agent.
        Called automatically by agent's reference monitor.

        Args:
            agent_id: ID of agent performing action
            action: The action being performed
            allowed: Whether action was allowed or blocked
        """
        event = GlobalActionEvent(
            timestamp=action.timestamp,
            agent_id=agent_id,
            action_type=action.action_type,
            action_data=action.__dict__,
            mfotl_events=action.to_mfotl(),  # Returns list[str]
            allowed=allowed
        )
        self.global_events.append(event)

    def get_global_log(self) -> str:
        """
        Get MFOTL-formatted global log of all actions across all agents.

        Returns:
            MFOTL log string with all events from all agents
        """
        if not self.global_events:
            return "(empty global log)"

        # Group by timestamp
        events_by_time = {}
        for event in self.global_events:
            if event.timestamp not in events_by_time:
                events_by_time[event.timestamp] = []
            events_by_time[event.timestamp].append(event)

        # Build MFOTL log
        log_lines = []
        for ts in sorted(events_by_time.keys()):
            log_lines.append(f"@{ts}")
            for event in events_by_time[ts]:
                # Add agent_id prefix to make it clear which agent did what
                # mfotl_events is a list of predicate strings
                for mfotl_event in event.mfotl_events:
                    log_lines.append(f"{mfotl_event}  # agent={event.agent_id}")

        return "\n".join(log_lines)

    def print_global_log(self):
        """Print global action log in readable format"""
        print("=" * 70)
        print("Global Action Log (All Agents)")
        print("=" * 70)
        print()

        if not self.global_events:
            print("(no actions logged)")
            return

        for event in self.global_events:
            status = "✓ ALLOWED" if event.allowed else "✗ BLOCKED"
            print(f"[@{event.timestamp}] {event.agent_id} → {event.action_type} [{status}]")
            # mfotl_events is a list of predicate strings
            for mfotl_event in event.mfotl_events:
                print(f"  MFOTL: {mfotl_event}")
            print()

    def get_agent_actions(self, agent_id: str) -> list[GlobalActionEvent]:
        """
        Get all actions for a specific agent.

        Args:
            agent_id: ID of agent

        Returns:
            List of actions from that agent
        """
        return [e for e in self.global_events if e.agent_id == agent_id]

    def get_blocked_actions(self) -> list[GlobalActionEvent]:
        """
        Get all blocked actions across all agents.

        Returns:
            List of blocked actions
        """
        return [e for e in self.global_events if not e.allowed]

    def clear(self):
        """Clear all logged events"""
        self.global_events.clear()

    def get_next_timestamp(self) -> int:
        """
        Get current wall clock timestamp in milliseconds.
        Uses real time to ensure events are globally ordered with actual timing.

        Returns:
            Current timestamp in milliseconds since epoch
        """
        return int(time.time() * 1000)

    def get_stats(self) -> dict:
        """
        Get statistics about logged actions.

        Returns:
            Dict with counts and stats
        """
        total = len(self.global_events)
        allowed = sum(1 for e in self.global_events if e.allowed)
        blocked = total - allowed

        # Count by agent
        by_agent = {}
        for event in self.global_events:
            if event.agent_id not in by_agent:
                by_agent[event.agent_id] = {"allowed": 0, "blocked": 0}
            if event.allowed:
                by_agent[event.agent_id]["allowed"] += 1
            else:
                by_agent[event.agent_id]["blocked"] += 1

        return {
            "total_actions": total,
            "allowed": allowed,
            "blocked": blocked,
            "by_agent": by_agent,
            "registered_agents": list(self.registered_agents.keys())
        }
