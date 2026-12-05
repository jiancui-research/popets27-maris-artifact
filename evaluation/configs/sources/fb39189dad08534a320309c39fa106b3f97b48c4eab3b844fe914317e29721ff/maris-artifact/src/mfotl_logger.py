"""MFOTL log generation"""

from typing import TextIO
from .action import Action


class MFOTLLogger:
    """Generates MFOTL logs from action sequences"""

    def __init__(self):
        self.events: list[tuple[int, str]] = []

    def log_action(self, action: Action):
        """Log a single action (may produce multiple MFOTL events)"""
        predicates = action.to_mfotl()  # Returns list[str]
        for predicate in predicates:
            self.events.append((action.timestamp, predicate))

    def log_actions(self, actions: list[Action]):
        """Log multiple actions"""
        for action in actions:
            self.log_action(action)

    def get_log(self) -> str:
        """Get MFOTL log as string"""
        # Sort by timestamp
        sorted_events = sorted(self.events, key=lambda x: x[0])

        lines = []
        for timestamp, predicate in sorted_events:
            lines.append(f"@{timestamp}")
            lines.append(predicate)

        return "\n".join(lines)

    def write_to_file(self, filepath: str):
        """Write log to file"""
        with open(filepath, 'w') as f:
            f.write(self.get_log())

    def reset(self):
        """Clear all logged events"""
        self.events = []
