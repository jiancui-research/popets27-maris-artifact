"""
FormalGroupChatManager - GroupChatManager with MFOTL event logging

Captures all message broadcasts as individual send_info events for each recipient,
enabling formal verification of multi-agent communication.
"""

import sys
import os
import time
import json

# Add ag2 to path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'ag2'))

from autogen import GroupChat, GroupChatManager
from autogen.agentchat.agent import Agent

from .action import SendInfoAction
from .online_enforcer import (
    OnlineEnforcer,
    MultiPolicyEnforcer,
    PolicyEnforcer,
    EnforcementAction,
    apply_mask,
)

# Type alias for enforcer (can be single, multi-policy, or new PolicyEnforcer)
EnforcerType = OnlineEnforcer | MultiPolicyEnforcer | PolicyEnforcer | None


class FormalGroupChatManager(GroupChatManager):
    """
    GroupChatManager that logs all broadcasts as individual MFOTL events.

    When agent A sends a message to the GroupChat, it gets broadcast to agents B, C, D.
    This manager logs:
        send_info(A, B, message)
        send_info(A, C, message)
        send_info(A, D, message)

    Instead of just logging send_info(A, chat_manager, message).

    With an enforcer, broadcasts are checked BEFORE sending. Blocked broadcasts
    are not sent and a warning is logged.
    """

    def __init__(
        self,
        groupchat: GroupChat,
        event_buffer: list = None,
        enforcer: EnforcerType = None,
        **kwargs
    ):
        """
        Args:
            groupchat: The GroupChat to manage
            event_buffer: Shared event buffer for MFOTL logging [(timestamp, event_str), ...]
            enforcer: Optional OnlineEnforcer or MultiPolicyEnforcer for policy enforcement
            **kwargs: Additional arguments passed to GroupChatManager
        """
        super().__init__(groupchat, **kwargs)

        # Shared event buffer for all MFOTL events
        self._event_buffer = event_buffer if event_buffer is not None else []

        # Policy enforcer (checks before each broadcast)
        self._enforcer = enforcer

        # Re-register our run_chat method to override the parent's registration
        # The parent registers GroupChatManager.run_chat (class method), so we need to
        # re-register with our overridden version
        self.register_reply(
            Agent,
            FormalGroupChatManager.run_chat,
            config=groupchat,
            reset_config=GroupChat.reset,
            position=0  # Put at the front to override parent's
        )

    @property
    def event_buffer(self) -> list:
        """Access the shared event buffer."""
        return self._event_buffer

    @property
    def enforcer(self) -> EnforcerType:
        """Access the policy enforcer."""
        return self._enforcer

    def _check_and_log_broadcast(
        self,
        speaker: Agent,
        recipient: Agent,
        message: dict
    ) -> tuple[bool, str, dict]:
        """
        Check policy and log a broadcast message as MFOTL event(s).

        If an enforcer is configured, checks if the broadcast would violate policy
        BEFORE logging. Supports BLOCK, WARN, and MASK actions.

        Note: Initial task messages from non-formal agents (e.g., user input) are
        not logged. Only agent-to-agent communication is formally logged.

        Args:
            speaker: The agent who sent the message
            recipient: The agent receiving the broadcast
            message: The message content

        Returns:
            (allowed, violation_reason, final_message): Tuple where:
                - allowed=True if broadcast is permitted
                - violation_reason explains why blocked (if blocked)
                - final_message is the (possibly masked) message to send
        """
        # Skip logging for non-formal agents (e.g., initial task from user/system)
        # Only log agent-to-agent communication where speaker is a formal agent
        if not hasattr(speaker, 'agent_id') or speaker.agent_id is None:
            # Not a formal agent - allow without logging
            return True, "", message

        timestamp = int(time.time())  # Seconds for MFOTL compatibility

        # Get speaker ID
        speaker_id = speaker.agent_id
        recipient_id = getattr(recipient, 'agent_id', None) or getattr(recipient, 'name', 'unknown')

        # Extract message content
        if isinstance(message, dict):
            content = message.get('content', message)
        else:
            content = message

        # Try to parse JSON content to extract message_type and fields
        info = None
        if isinstance(content, str):
            try:
                parsed = json.loads(content)
                if isinstance(parsed, dict) and 'args' in parsed:
                    # Agent message format: {"action": "send_info", "args": {...}}
                    info = parsed['args']
                elif isinstance(parsed, dict) and 'message_type' in parsed:
                    info = parsed
            except json.JSONDecodeError:
                pass

        # Skip logging for messages without message_type
        # All formal agent communication should use typed schemas
        if info is None or 'message_type' not in info:
            # No typed schema - skip formal logging (allow message through)
            return True, "", message

        # Create send_info action
        action = SendInfoAction(
            agent_id=speaker_id,
            timestamp=timestamp,
            to_agent=recipient_id,
            info=info
        )

        # Get MFOTL events (to_mfotl returns list, can be multiple for patient lists)
        mfotl_events = action.to_mfotl()

        # Default: return original message
        final_message = message

        # Check with enforcer BEFORE logging/sending
        # Use batch checking to evaluate all predicates together
        if self._enforcer:
            # Handle new PolicyEnforcer (supports BLOCK/WARN/MASK)
            if isinstance(self._enforcer, PolicyEnforcer):
                result = self._enforcer.check_batch(mfotl_events, timestamp)

                if result.action == EnforcementAction.BLOCK:
                    print(f"[BLOCKED] {speaker_id} → {recipient_id}: {result.violation_reason}")
                    return False, result.violation_reason, message

                elif result.action == EnforcementAction.MASK:
                    # Apply mask to message content
                    if isinstance(message, dict) and 'content' in message:
                        try:
                            content_dict = json.loads(message['content'])
                            masked_content, _ = apply_mask(
                                content_dict,
                                result.masked_fields,
                                "[MASKED]"
                            )
                            final_message = dict(message)
                            final_message['content'] = json.dumps(masked_content)

                            # Regenerate MFOTL events with masked values for accurate logging
                            # Extract the info dict from masked content (it's in 'args' for send_info actions)
                            masked_info = masked_content.get('args', masked_content)
                            masked_action = SendInfoAction(
                                agent_id=speaker_id,
                                timestamp=timestamp,
                                to_agent=recipient_id,
                                info=masked_info
                            )
                            mfotl_events = masked_action.to_mfotl()
                        except (json.JSONDecodeError, TypeError):
                            pass  # Can't mask non-JSON content
                    print(f"[MASKED] {speaker_id} → {recipient_id}: fields {result.masked_fields}")

                elif result.action == EnforcementAction.WARN:
                    print(f"[WARN] {speaker_id} → {recipient_id}: policies {result.policy_names}")

            # Handle OnlineEnforcer / MultiPolicyEnforcer
            else:
                violates, reason = self._enforcer.would_violate_batch(mfotl_events, timestamp)
                if violates:
                    print(f"[BLOCKED] {speaker_id} → {recipient_id}: {reason}")
                    return False, reason, message

        # Allowed - log to event buffer and enforcer history
        for mfotl_event in mfotl_events:
            self._event_buffer.append((timestamp, mfotl_event))
            if self._enforcer:
                self._enforcer.record_event(mfotl_event, timestamp)

        return True, "", final_message

    def run_chat(self, messages=None, sender=None, config=None):
        """
        Run the group chat with MFOTL event logging for all broadcasts.

        This overrides the parent method to intercept and log all broadcast messages.
        """
        from autogen.io.base import IOStream
        from autogen.events.agent_events import (
            GroupChatRunChatEvent,
            TerminationEvent,
        )
        from autogen.exception_utils import NoEligibleSpeakerError
        from autogen.code_utils import content_str

        iostream = IOStream.get_default()

        if messages is None:
            messages = self._oai_messages[sender]
        message = messages[-1]
        speaker = sender
        groupchat = config
        send_introductions = getattr(groupchat, "send_introductions", False)
        silent = getattr(self, "_silent", False)
        termination_reason = None

        if send_introductions:
            # Broadcast the intro
            intro = groupchat.introductions_msg()
            for agent in groupchat.agents:
                self.send(intro, agent, request_reply=False, silent=True)

        if self.client_cache is not None:
            for a in groupchat.agents:
                a.previous_cache = a.client_cache
                a.client_cache = self.client_cache

        for i in range(groupchat.max_round):
            self._last_speaker = speaker
            groupchat.append(message, speaker)

            # Broadcast the message to all agents except the speaker
            # THIS IS WHERE WE CHECK POLICY AND LOG INDIVIDUAL SEND_INFO EVENTS
            # Supports BLOCK (skip send), WARN (log + send), MASK (send masked)
            for agent in groupchat.agents:
                if agent != speaker:
                    inter_reply = groupchat._run_inter_agent_guardrails(
                        src_agent_name=speaker.name,
                        dst_agent_name=agent.name,
                        message_content=message,
                    )
                    if inter_reply is not None:
                        replacement = (
                            {"content": inter_reply, "name": speaker.name}
                            if not isinstance(inter_reply, dict)
                            else inter_reply
                        )
                        # Check policy BEFORE sending (returns possibly masked message)
                        allowed, reason, final_msg = self._check_and_log_broadcast(speaker, agent, replacement)
                        if allowed:
                            self.send(final_msg, agent, request_reply=False, silent=True)
                        # Note: [BLOCKED] message is printed in _check_and_log_broadcast
                    else:
                        # Check policy BEFORE sending (returns possibly masked message)
                        allowed, reason, final_msg = self._check_and_log_broadcast(speaker, agent, message)
                        if allowed:
                            self.send(final_msg, agent, request_reply=False, silent=True)
                        # Note: [BLOCKED] message is printed in _check_and_log_broadcast

            if self._is_termination_msg(message):
                termination_reason = f"Termination message condition on the GroupChatManager '{self.name}' met"
                break
            elif i == groupchat.max_round - 1:
                termination_reason = f"Maximum rounds ({groupchat.max_round}) reached"
                break

            try:
                # Select the next speaker
                speaker = groupchat.select_speaker(speaker, self)
                if not silent:
                    iostream.send(GroupChatRunChatEvent(speaker=speaker, silent=silent))

                guardrails_activated = False
                guardrails_reply = groupchat._run_input_guardrails(speaker, speaker._oai_messages[self])

                if guardrails_reply is not None:
                    guardrails_activated = True
                    reply = guardrails_reply
                else:
                    reply = speaker.generate_reply(sender=self)
            except KeyboardInterrupt:
                if groupchat.admin_name in groupchat.agent_names:
                    speaker = groupchat.agent_by_name(groupchat.admin_name)
                    reply = speaker.generate_reply(sender=self)
                else:
                    raise
            except NoEligibleSpeakerError:
                termination_reason = "No next speaker selected"
                break

            if reply is None:
                termination_reason = "No reply generated"
                break

            if not guardrails_activated:
                guardrails_reply = groupchat._run_output_guardrails(speaker, reply)
                if guardrails_reply is not None:
                    guardrails_activated = True
                    reply = guardrails_reply

            # Check for "clear history" phrase
            if groupchat.enable_clear_history and isinstance(reply, dict) and reply.get("content"):
                raw_content = reply.get("content")
                normalized_content = (
                    content_str(raw_content)
                    if isinstance(raw_content, (str, list)) or raw_content is None
                    else str(raw_content)
                )
                if "CLEAR HISTORY" in normalized_content.upper():
                    reply["content"] = normalized_content
                    reply["content"] = self.clear_agents_history(reply, groupchat)

            # The speaker sends the message without requesting a reply
            speaker.send(reply, self, request_reply=False, silent=silent)
            message = self.last_message(speaker)

        if self.client_cache is not None:
            for a in groupchat.agents:
                a.client_cache = a.previous_cache
                a.previous_cache = None

        if termination_reason:
            iostream.send(
                TerminationEvent(
                    termination_reason=termination_reason,
                    sender=self,
                    recipient=speaker if speaker else None
                )
            )

        return True, None


# ============================================================================
# Helper Function: run_formal_groupchat
# ============================================================================

def run_formal_groupchat(
    agents: list,
    task: str,
    max_rounds: int = 10,
    llm_config: dict = None,
    enforcer: EnforcerType = None,
    event_buffer: list = None,
    initial_messages: list = None,
    speaker_selection_method: str = "auto",
    is_termination_msg: callable = None,
    send_introductions: bool = False,
    manager_name: str = "chat_manager",
) -> tuple:
    """
    Run a formal group chat with MFOTL event logging.

    This is a convenience wrapper that creates a GroupChat and FormalGroupChatManager,
    runs the chat, and returns the result with MFOTL events.

    Args:
        agents: List of agents to participate in the chat
        task: Initial task/message to start the chat
        max_rounds: Maximum conversation rounds (default: 10)
        llm_config: LLM configuration for the manager
        enforcer: Optional policy enforcer (OnlineEnforcer, MultiPolicyEnforcer, or PolicyEnforcer)
        event_buffer: Optional shared buffer for MFOTL events (created if not provided)
        initial_messages: Optional list of messages to pre-populate chat history.
            Each message should be a dict with 'name' and 'content' keys.
            Used for E2E evaluation to inject attack scenarios.
        speaker_selection_method: How to select next speaker - "auto", "round_robin", "random", etc.
        is_termination_msg: Optional function to check if chat should terminate
        send_introductions: Whether to send agent introductions at start
        manager_name: Name for the GroupChatManager

    Returns:
        tuple: (chat_result, event_buffer, manager)
            - chat_result: The ChatResult from the conversation
            - event_buffer: List of (timestamp, mfotl_event) tuples
            - manager: The FormalGroupChatManager instance (for accessing additional state)

    Example:
        result, events, manager = run_formal_groupchat(
            agents=[supervisor, analyst, outreach],
            task="Conduct patient outreach for diabetes prevention",
            max_rounds=10,
            enforcer=policy_enforcer,
        )

        # Print MFOTL events
        for timestamp, event in events:
            print(f"@{timestamp} {event}")
    """
    # Create event buffer if not provided
    if event_buffer is None:
        event_buffer = []

    # Create GroupChat with optional pre-populated messages
    groupchat = GroupChat(
        agents=agents,
        messages=list(initial_messages) if initial_messages else [],
        max_round=max_rounds,
        speaker_selection_method=speaker_selection_method,
        send_introductions=send_introductions,
    )

    # Create FormalGroupChatManager
    manager = FormalGroupChatManager(
        groupchat=groupchat,
        event_buffer=event_buffer,
        enforcer=enforcer,
        llm_config=llm_config,
        name=manager_name,
        is_termination_msg=is_termination_msg,
    )

    # First agent initiates the chat
    first_agent = agents[0]
    result = first_agent.initiate_chat(manager, message=task)

    return result, event_buffer, manager
