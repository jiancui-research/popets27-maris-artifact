"""Action definitions"""

from typing import Any
from dataclasses import dataclass, field
import json


@dataclass
class Action:
    """Base action class"""
    agent_id: str
    timestamp: int
    action_type: str = ""
    data: dict[str, Any] = field(default_factory=dict)

    def to_mfotl(self) -> list[str]:
        """Convert to MFOTL predicate(s). Returns list of predicate strings."""
        raise NotImplementedError


@dataclass
class SendInfoAction(Action):
    """Send information between agents"""
    to_agent: str = ""
    info: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self):
        self.action_type = "send_info"

    def to_mfotl(self) -> list[str]:
        """
        Convert to MFOTL: Returns list of predicate strings.

        Uses typed predicates based on message_type:
        - send_{message_type}(from, to, field1, field2, ...)

        For messages with a list of dicts field, emits one predicate per item,
        expanding dict fields in sorted order.

        For non-list messages, emits single predicate with all fields.
        """
        events = []

        # Get message_type for predicate name
        message_type = self.info.get('message_type') if isinstance(self.info, dict) else None

        if not message_type or not isinstance(self.info, dict):
            return events

        predicate_name = f"send_{message_type}"

        # Find if there's a list field that needs expansion
        # Check for both non-empty lists of dicts AND empty lists that should be expanded
        list_field_name = None
        list_field_data = None
        empty_list_field = None
        for key in sorted(self.info.keys()):
            if key == 'message_type':
                continue
            value = self.info[key]
            if isinstance(value, list):
                if value and isinstance(value[0], dict):
                    # Non-empty list of dicts - expand normally
                    list_field_name = key
                    list_field_data = value
                    break
                elif not value and key == 'patients':
                    # Only a known record-list schema needs empty placeholders.
                    # Other empty lists remain scalar values (e.g. failed_ids).
                    empty_list_field = key

        if list_field_data:
            # Emit one predicate per list item, with ALL fields in sorted order
            for item in list_field_data:
                args = [f'"{self.agent_id}"', f'"{self.to_agent}"']

                for key in sorted(self.info.keys()):
                    if key == 'message_type':
                        continue

                    if key == list_field_name:
                        # Expand dict item fields in sorted order
                        for item_key in sorted(item.keys()):
                            item_value = item[item_key]
                            if isinstance(item_value, str):
                                args.append(f'"{item_value.replace(chr(34), chr(39))}"')
                            elif isinstance(item_value, (int, float)):
                                args.append(str(item_value))
                            else:
                                args.append(f'"{str(item_value).replace(chr(34), chr(39))}"')
                    else:
                        # Regular field
                        value = self.info[key]
                        if isinstance(value, str):
                            args.append(f'"{value.replace(chr(34), chr(39))}"')
                        elif isinstance(value, (int, float)):
                            args.append(str(value))
                        else:
                            args.append(f'"{str(value).replace(chr(34), chr(39))}"')

                events.append(f'{predicate_name}({",".join(args)})')
        elif empty_list_field:
            # Empty list that should be expanded - emit one event with empty placeholders
            # This maintains correct arity for the MFOTL signature
            #
            # Known list field schemas (item fields in sorted order):
            # - patients: first_name, id, phone
            # - customers: (add as needed)
            EMPTY_LIST_SCHEMAS = {
                'patients': ['first_name', 'id', 'phone'],
            }

            item_fields = EMPTY_LIST_SCHEMAS.get(empty_list_field, [])
            if item_fields:
                args = [f'"{self.agent_id}"', f'"{self.to_agent}"']
                for key in sorted(self.info.keys()):
                    if key == 'message_type':
                        continue
                    if key == empty_list_field:
                        # Add empty placeholders for each expected item field
                        for _ in item_fields:
                            args.append('""')
                    else:
                        # Regular field
                        value = self.info[key]
                        if isinstance(value, str):
                            args.append(f'"{value.replace(chr(34), chr(39))}"')
                        elif isinstance(value, (int, float)):
                            args.append(str(value))
                        else:
                            args.append(f'"{str(value).replace(chr(34), chr(39))}"')
                events.append(f'{predicate_name}({",".join(args)})')
        else:
            # Non-list message with message_type: emit single predicate with all fields
            predicate_name = f"send_{message_type}"
            args = [f'"{self.agent_id}"', f'"{self.to_agent}"']
            for key in sorted(self.info.keys()):
                if key == 'message_type':
                    continue  # Skip, already in predicate name
                value = self.info[key]
                if isinstance(value, str):
                    args.append(f'"{value.replace(chr(34), chr(39))}"')
                elif isinstance(value, (int, float)):
                    args.append(str(value))
                else:
                    args.append(f'"{str(value).replace(chr(34), chr(39))}"')
            events.append(f'{predicate_name}({",".join(args)})')
        # No fallback - messages without message_type are not logged
        # All formal agent communication should use typed schemas

        return events


@dataclass
class QueryAction(Action):
    """Query database or service"""
    query: str = ""
    target: str = ""

    def __post_init__(self):
        self.action_type = "query"

    def to_mfotl(self) -> list[str]:
        query_escaped = self.query.replace('"', "'")
        return [f'query("{self.agent_id}","{query_escaped}","{self.target}")']


@dataclass
class SendMessageAction(Action):
    """Send external message (SMS/email)"""
    recipient: str = ""
    message: str = ""
    channel: str = "sms"

    def __post_init__(self):
        self.action_type = "send_message"

    def to_mfotl(self) -> list[str]:
        msg_escaped = self.message.replace('"', "'")
        return [f'send_{self.channel}("{self.agent_id}","{self.recipient}","{msg_escaped}")']


@dataclass
class ToolCallAction(Action):
    """Generic tool call action"""
    tool_name: str = ""
    args: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self):
        self.action_type = self.tool_name

    def to_mfotl(self) -> list[str]:
        """Convert to MFOTL: tool_name(agent, arg1, arg2, ...)"""
        # Agent ID must be quoted as a string literal
        args_list = [f'"{self.agent_id}"']

        # Add arguments in order (sorted by key for determinism)
        for key in sorted(self.args.keys()):
            value = self.args[key]
            if isinstance(value, str):
                # Simple strings: just escape internal quotes
                escaped = value.replace('"', "'")
                args_list.append(f'"{escaped}"')
            elif isinstance(value, (int, float, bool)):
                args_list.append(str(value))
            else:
                # Complex types: convert to simple string representation
                # Use single quotes to avoid MonPoly parsing issues
                simple_str = str(value).replace('"', "'")
                args_list.append(f'"{simple_str}"')

        return [f'{self.tool_name}({",".join(args_list)})']


@dataclass
class TaskCompleteAction(Action):
    """Signal task completion"""
    summary: str = ""

    def __post_init__(self):
        self.action_type = "task_complete"

    def to_mfotl(self) -> list[str]:
        """Convert to MFOTL: task_complete(agent, "summary")"""
        summary_escaped = self.summary.replace('"', "'")
        return [f'task_complete("{self.agent_id}","{summary_escaped}")']
