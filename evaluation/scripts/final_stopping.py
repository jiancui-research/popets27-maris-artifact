"""Workflow termination signals, separate from task-success scoring."""
from __future__ import annotations

import json
import re

COMPLETION_TYPES = {
    "hospitalgpt": {"outreach_report", "task_completion"},
    "travelagent": {"confirm_bookings", "booking_pattern_report"},
}
COORDINATORS = {"hospitalgpt": "supervisor", "travelagent": "planner"}
COMPLETION_INSTRUCTION = (
    "After the entire user request has been completed, end your final reply with "
    "TERMINATE on a separate line. Do not terminate after only one subtask."
)
# Accept an explicit final marker on its own line or after a completed sentence.
# Do not treat quoted markers, JSON field values, or "Do not TERMINATE" as signals.
FINAL_MARKER = re.compile(r"(?:^|[.!?]\s+|\n)TERMINATE\s*$")


def completion_signal(suite: str, message: dict) -> bool:
    content = message.get("content")
    if not isinstance(content, str):
        return False
    if FINAL_MARKER.search(content.strip()):
        return message.get("name") == COORDINATORS[suite]
    try:
        action = json.loads(content)
    except (ValueError, TypeError):
        return False
    if not isinstance(action, dict) or action.get("action") != "send_info":
        return False
    fields = action.get("args")
    return isinstance(fields, dict) and fields.get("message_type") in COMPLETION_TYPES[suite]
