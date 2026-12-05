"""
A2A Formal Adapter - Formal Verification for A2A Protocol Agents

Provides formal verification for agent-to-agent messages that cross a process
boundary, the way langgraph_formal.py does for graph edges:
- Reference monitor on every message, in BOTH directions
- MFOTL events built by the artifact's own SendInfoAction.to_mfotl()
- Policy enforcement (BLOCK/MASK) before the message reaches the wire

Key differences from LangGraph:
- The recipient is named by the transport (a URL), not by a graph edge
- Sender and receiver are different processes, each with its own enforcer and
  its own event history: the sender checks the message it is about to send,
  and the receiver checks that same message again when it arrives
- The reply is a message too, so it is checked as an egress event before it
  is enqueued, the direction protocol wrappers usually leave unchecked. That
  check is the server's; the client does not re-check what it receives

Components:
- MessageMonitor: the single enforcement point, shared by all three hooks
- FormalA2AExecutor: a2a-sdk AgentExecutor; checks ingress, then the reply
- FormalA2AServer: wires the executor into a Starlette ASGI application
- FormalA2AClient: checks egress before any network call is made
- agent_card_from_spec: derives the advertised skills from the agent spec

Wire format: one JSON object carried in a text part. Its "message_type" names
the predicate (send_<message_type>), its "from" names the sender, and every
remaining field becomes a predicate argument. "from" is stripped before the
action is built, so the events are byte-identical to the ones the AG2 path
emits for the same message and need no new .sig line. Peer identity is
self-asserted and NOT authenticated; the recipient is always the server's own
agent_id, so recipient-keyed policies still hold. On the client side the
recipient is the peer_id the events are keyed by, so connect() refuses a peer
whose agent card names another agent. Authentication belongs in the SDK's
security schemes.

Here the payload shape is chosen by a remote, unauthenticated peer rather than
by a locally schema-validated action, so two gates run before the enforcer and
both fail closed:
- a payload that yields no MFOTL event (no "message_type") is REJECTED rather
  than allowed, a deliberate divergence from EdgeMonitor.log_edge: such a
  message would travel unpoliced, which is what this adapter exists to prevent
- an event the policy signature cannot type (undefined predicate, or an
  argument count that is not the predicate's arity) is REJECTED, since it is
  not the event any policy quantifies over, and an undefined predicate makes
  MonPoly exit on a parse error the enforcer would read as "nothing matched"

Requires the optional [a2a] extra (a2a-sdk, starlette, httpx). Nothing on the
paper's reproduction path imports this module.
"""

import asyncio
import json
import time
from typing import TYPE_CHECKING, Any, Callable, Iterable, Optional

# A2A SDK imports (>=1.1.2)
from a2a.client import ClientConfig, create_client
from a2a.helpers import (
    get_message_text,
    get_stream_response_text,
    new_task,
    new_text_message,
    new_text_part,
)
from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.events import EventQueue
from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.routes import create_agent_card_routes, create_jsonrpc_routes
from a2a.server.tasks import InMemoryTaskStore, TaskUpdater
from a2a.types import (
    AgentCapabilities,
    AgentCard,
    AgentInterface,
    AgentSkill,
    Role,
    SendMessageRequest,
    TaskState,
)
from a2a.utils import DEFAULT_RPC_URL, TransportProtocol
from starlette.applications import Starlette

# Reuse the artifact's own action vocabulary and enforcement primitives
from .action import SendInfoAction
from .online_enforcer import EnforcementAction, apply_mask

if TYPE_CHECKING:
    from .enforcer_interface import PolicyEnforcerBase
    from .formal_agent import AgentSpec


# Envelope key carrying the self-asserted sender id. Removed before the
# SendInfoAction is built so it never becomes a predicate argument.
FROM_FIELD = "from"

# Rejection reason when a payload produces no MFOTL event at all.
NO_EVENT_REASON = (
    "no 'message_type': the payload yields no MFOTL event, "
    "so it would travel unpoliced"
)


# ============================================================================
# MessageMonitor - the single enforcement point
# ============================================================================

class MessageMonitor:
    """
    Checks one agent-to-agent message against the policy before it has effect.

    Every hook in this module goes through :meth:`check`: the client before it
    sends, the server before it hands a message to its handler, and the server
    again before the reply is enqueued.

    The enforcer is threaded down unchanged, as in FormalStateGraph. Both
    shapes used in this artifact are accepted: ``check(event, ts) ->
    EnforcementResult`` (PolicyEnforcer and any PolicyEnforcerBase baseline)
    and the legacy ``would_violate(event, ts) -> (bool, str)``. An object with
    neither is rejected rather than silently allowed.

    PolicyEnforcer.check() shells out to MonPoly and mutates shared history,
    so the whole check-and-record sequence runs in a worker thread under a
    lock. Checks are therefore serialised by design.

    When the enforcer carries an EnforcementConfig, its parsed .sig gates every
    event before the enforcer sees it (see :meth:`_typed_by_signature`). An
    enforcer without one, such as a baseline behind the PolicyEnforcerBase
    seam, is checked as before: there is no signature to gate against.
    """

    def __init__(self, enforcer: "PolicyEnforcerBase", verbose: bool = False):
        """
        Args:
            enforcer: Policy enforcer, threaded down unchanged
            verbose: If True, print BLOCK and MASK decisions
        """
        self.enforcer = enforcer
        self.verbose = verbose
        self._lock = asyncio.Lock()
        # EnforcementConfig already parses the .sig into name -> [(param, type)].
        self._signature = getattr(
            getattr(enforcer, "config", None), "_sig_predicates", None
        )

    async def check(
        self,
        from_agent: str,
        to_agent: str,
        payload: Any,
        timestamp: Optional[int] = None,
    ) -> tuple[bool, str, Any]:
        """
        Check one message and, if allowed, record it.

        Args:
            from_agent: Sender agent id (first predicate argument)
            to_agent: Recipient agent id (second predicate argument)
            payload: Message dict; its 'message_type' names the predicate
            timestamp: Event timestamp in SECONDS (defaults to now), matching
                       the AG2 and LangGraph paths and the shipped .sig files

        Returns:
            (allowed, reason, payload) - on MASK the payload is the masked
            copy that must go on the wire; on block it is returned unchanged
            and nothing has been recorded.

        On MASK the event recorded here is the masked one, so this end's
        history says what actually crossed the process boundary. The AG2 path
        differs: it records the unmasked event and masks only the outgoing
        copy.
        """
        if timestamp is None:
            timestamp = int(time.time())

        async with self._lock:
            allowed, reason, payload = await asyncio.to_thread(
                self._check_and_record, from_agent, to_agent, payload, timestamp
            )

        if not allowed and self.verbose:
            print(f"[BLOCKED] {from_agent} -> {to_agent}: {reason}")

        return allowed, reason, payload

    def _check_and_record(
        self,
        from_agent: str,
        to_agent: str,
        payload: Any,
        timestamp: int,
    ) -> tuple[bool, str, Any]:
        """Synchronous body of :meth:`check`, run in a worker thread."""
        events = self._to_events(from_agent, to_agent, payload)
        if not events:
            # Fail closed: no event means no policy could ever see this message.
            return False, NO_EVENT_REASON, payload

        for event in events:
            typed, reason = self._typed_by_signature(event)
            if not typed:
                return False, reason, payload

        masked_fields: list[str] = []
        for event in events:
            allowed, reason, fields = self._decide(event, timestamp)
            if not allowed:
                return False, reason, payload
            for field_name in fields:
                if field_name not in masked_fields:
                    masked_fields.append(field_name)

        if masked_fields:
            # apply_mask returns (masked, original_values) - unpack it, and
            # re-derive the events so the recorded history matches the wire.
            payload, _originals = apply_mask(payload, masked_fields)
            events = self._to_events(from_agent, to_agent, payload)
            if not events:
                return False, NO_EVENT_REASON, payload
            if self.verbose:
                print(f"[MASKED] {from_agent} -> {to_agent}: {masked_fields}")

        for event in events:
            self.enforcer.record_event(event, timestamp)

        return True, "", payload

    @staticmethod
    def _to_events(from_agent: str, to_agent: str, payload: Any) -> list[str]:
        """Build the MFOTL events for a message, exactly as the AG2 path does."""
        action = SendInfoAction(
            agent_id=from_agent,
            timestamp=0,  # unused by to_mfotl(); the check carries the timestamp
            to_agent=to_agent,
            info=payload if isinstance(payload, dict) else {},
        )
        return action.to_mfotl()

    def _typed_by_signature(self, event: str) -> tuple[bool, str]:
        """
        Reject an event the policy signature cannot type. Returns (typed, reason).

        The remote peer chooses the payload's fields, so it also chooses the
        predicate name and the argument count, and neither is the event a
        policy quantifies over unless it types. An undefined predicate is worse
        than useless: MonPoly exits on a parse error with no output, which the
        enforcer reads as "no rule matched", and the event is then recorded and
        replayed on every later check, so one such message leaves the process
        enforcing nothing. The AG2 and LangGraph paths never reach this case;
        their actions are validated against the declared schema before they are
        emitted.

        Skipped when the enforcer carries no EnforcementConfig, there being no
        signature to check against.
        """
        if self._signature is None:
            return True, ""

        name, arity = _split_event(event)
        params = self._signature.get(name)
        if params is None:
            return False, f"rejected: '{name}' is not in the policy signature"
        if len(params) != arity:
            return False, (
                f"rejected: {name} takes {len(params)} arguments in the policy "
                f"signature, this message yields {arity}"
            )
        return True, ""

    def _decide(self, event: str, timestamp: int) -> tuple[bool, str, list[str]]:
        """Ask the enforcer about one event. Returns (allowed, reason, mask_fields)."""
        if hasattr(self.enforcer, "check"):
            result = self.enforcer.check(event, timestamp)
            blocked = not result.allowed or result.action == EnforcementAction.BLOCK
            if blocked:
                return False, _format_reason(result), []
            return True, "", list(getattr(result, "masked_fields", None) or [])

        if hasattr(self.enforcer, "would_violate"):
            violates, reason = self.enforcer.would_violate(event, timestamp)
            if violates:
                return False, reason, []
            return True, "", []

        return False, "rejected: enforcer has neither check() nor would_violate()", []


def _split_event(event: str) -> tuple[str, int]:
    """
    Split an MFOTL event into its predicate name and argument count.

    Commas inside a quoted argument do not separate arguments, so the scan
    tracks quotes. to_mfotl() replaces any double quote inside a value with a
    single one, so no argument can contain an escaped quote.
    """
    name, _, rest = event.partition("(")
    args = rest[:-1] if rest.endswith(")") else rest
    if not args:
        return name, 0

    count = 1
    in_quotes = False
    for char in args:
        if char == '"':
            in_quotes = not in_quotes
        elif char == "," and not in_quotes:
            count += 1
    return name, count


def _format_reason(result) -> str:
    """
    Render an EnforcementResult as a reason string naming the policy once.

    PolicyEnforcer already names the rules in violation_reason ("Blocked by:
    <names>"), so the names are prepended only when the reason does not carry
    them, as for an enforcer behind the PolicyEnforcerBase seam that reports a
    reason of its own.
    """
    names = ", ".join(result.policy_names or [])
    reason = result.violation_reason or ""
    if names and names not in reason:
        return f"{names}: {reason}" if reason else names
    return reason or "blocked by policy"


# ============================================================================
# Agent Card - the advertised surface, derived from the spec
# ============================================================================

def _message_types(spec: "AgentSpec") -> dict[str, dict]:
    """
    Message types the spec admits, i.e. the send_X predicates this agent emits.

    Every shipped config puts the message schemas directly under send_info,
    with the agent's tools as siblings of it, so only send_info is read: a
    tool is an admitted action but not a message any policy quantifies over.
    A spec that declares no send_info admits no message types, and the
    executor then rejects every reply.
    """
    actions = spec.allowed_actions
    send_info = actions.get("send_info") if isinstance(actions, dict) else None
    if not isinstance(send_info, dict):
        return {}
    return {name: s for name, s in send_info.items() if isinstance(s, dict)}


def agent_card_from_spec(
    spec: "AgentSpec",
    url: str,
    version: str = "1.0.0",
) -> AgentCard:
    """
    Build an A2A Agent Card whose skills are the spec's message types.

    Deriving the skills mechanically keeps the advertised surface from
    drifting away from the admitted one: a skill exists exactly when the spec
    declares the message type whose send_X predicate the policies quantify
    over, and FormalA2AExecutor enqueues a reply only if its message_type is on
    that same list. Tools and built-in actions are not messages, so they are
    not advertised.

    Args:
        spec: AgentSpec defining the agent's admitted messages
        url: URL the agent is served at (goes in supported_interfaces)
        version: Agent version string

    Returns:
        AgentCard advertising one JSONRPC interface
    """
    skills = [
        AgentSkill(
            id=name,
            name=name,
            description=schema.get("description", ""),
            tags=[],
        )
        for name, schema in _message_types(spec).items()
    ]

    return AgentCard(
        name=spec.agent_id,
        description=spec.description,
        version=version,
        supported_interfaces=[
            AgentInterface(url=url, protocol_binding=TransportProtocol.JSONRPC.value)
        ],
        capabilities=AgentCapabilities(streaming=False),
        default_input_modes=["text/plain"],
        default_output_modes=["text/plain"],
        skills=skills,
    )


# ============================================================================
# FormalA2AExecutor - server-side ingress and reply hooks
# ============================================================================

class FormalA2AExecutor(AgentExecutor):
    """
    AgentExecutor that mediates both the inbound message and the reply.

    The SDK's own extension point, so nothing reaches the handler without a
    policy decision first. Two checks per task:

    1. ingress - the peer's message, checked before the handler runs
    2. egress  - the handler's reply, checked before it is enqueued

    A message the policy blocks, one that is not a JSON object, one with no
    self-asserted "from", and one with no "message_type" all fail the task
    rather than proceeding.

    The reply is held to the spec as well as to the policy: its message_type
    must be one the agent declares, as ag2_formal_agent.py requires of a
    send_info. That is what keeps the advertised surface (the agent card's
    skills, derived from the same message types) equal to the admitted one.

    The handler is a plain callable ``dict -> dict``, following
    FormalStateGraph.add_node's node_func. It is run with asyncio.to_thread
    because this artifact is synchronous throughout.
    """

    def __init__(
        self,
        agent_id: str,
        monitor: MessageMonitor,
        handler: Callable[[dict], dict],
        declared_types: Iterable[str],
    ):
        """
        Args:
            agent_id: This agent's id; always the recipient of ingress events
            monitor: MessageMonitor holding the enforcer
            handler: Synchronous ``dict -> dict`` reply function
            declared_types: Message types the spec admits, i.e. the only
                            message_types a reply may carry
        """
        self.agent_id = agent_id
        self.monitor = monitor
        self.handler = handler
        self.declared_types = list(declared_types)

    async def execute(self, context: RequestContext, event_queue: EventQueue) -> None:
        """Check the inbound message, run the handler, then check the reply."""
        # 1.1.2 runs in task mode: the Task must be enqueued before any status
        # update, including the ones that report a policy block.
        if context.current_task is None:
            await event_queue.enqueue_event(
                new_task(
                    context.task_id,
                    context.context_id,
                    TaskState.TASK_STATE_SUBMITTED,
                )
            )
        updater = TaskUpdater(event_queue, context.task_id, context.context_id)

        try:
            payload = json.loads(context.get_user_input())
        except (TypeError, ValueError) as exc:
            await updater.failed(new_text_message(f"rejected: payload is not JSON ({exc})"))
            return

        if not isinstance(payload, dict):
            await updater.failed(new_text_message("rejected: payload is not a JSON object"))
            return

        peer = payload.pop(FROM_FIELD, None)
        if not peer:
            await updater.failed(
                new_text_message(f"rejected: payload has no '{FROM_FIELD}' field")
            )
            return

        allowed, reason, payload = await self.monitor.check(peer, self.agent_id, payload)
        if not allowed:
            await updater.failed(new_text_message(f"BLOCKED by policy: {reason}"))
            return

        await updater.start_work()

        try:
            reply = await asyncio.to_thread(self.handler, payload)
        except Exception as exc:  # surfaced as a task failure, not a 500
            await updater.failed(new_text_message(f"handler failed: {exc}"))
            return

        reply_type = reply.get("message_type") if isinstance(reply, dict) else None
        if reply_type not in self.declared_types:
            await updater.failed(new_text_message(
                f"rejected: reply message_type '{reply_type}' is not declared by "
                f"{self.agent_id}. Available: {self.declared_types}"
            ))
            return

        allowed, reason, reply = await self.monitor.check(self.agent_id, peer, reply)
        if not allowed:
            await updater.failed(new_text_message(f"BLOCKED by policy: {reason}"))
            return

        await updater.add_artifact([new_text_part(json.dumps(reply))], name="reply")
        await updater.complete()

    async def cancel(self, context: RequestContext, event_queue: EventQueue) -> None:
        """Cancel a running task."""
        updater = TaskUpdater(event_queue, context.task_id, context.context_id)
        await updater.cancel()


# ============================================================================
# FormalA2AServer - route wiring
# ============================================================================

class FormalA2AServer:
    """
    Serves one formally verified agent over A2A JSON-RPC.

    Usage:
        monitor = MessageMonitor(PolicyEnforcer(EnforcementConfig(policy_file)))
        server = FormalA2AServer("hotel_agent", spec, monitor, handler)

        app = server.build()   # Starlette ASGI app, for tests
        server.run()           # or serve it with uvicorn

    a2a-sdk 1.1.2 deleted A2AStarletteApplication, so the app is assembled
    from the route factories: the agent card at /.well-known/agent-card.json
    and the JSON-RPC endpoint at DEFAULT_RPC_URL.
    """

    def __init__(
        self,
        agent_id: str,
        spec: "AgentSpec",
        monitor: MessageMonitor,
        handler: Callable[[dict], dict],
        url: str = "http://127.0.0.1:8000/",
    ):
        """
        Args:
            agent_id: This agent's id
            spec: AgentSpec the agent card is derived from
            monitor: MessageMonitor holding the enforcer
            handler: Synchronous ``dict -> dict`` reply function
            url: URL the card advertises; should match where run() serves
        """
        self.agent_id = agent_id
        self.url = url
        self.card = agent_card_from_spec(spec, url)
        self.executor = FormalA2AExecutor(
            agent_id, monitor, handler, _message_types(spec)
        )
        self._request_handler = DefaultRequestHandler(
            agent_executor=self.executor,
            task_store=InMemoryTaskStore(),
            agent_card=self.card,
        )

    def build(self) -> Starlette:
        """Build the Starlette ASGI application."""
        return Starlette(
            routes=create_agent_card_routes(self.card)
            + create_jsonrpc_routes(self._request_handler, DEFAULT_RPC_URL)
        )

    def run(self, host: str = "127.0.0.1", port: int = 8000) -> None:
        """
        Serve the application with uvicorn.

        Args:
            host: Bind address
            port: Bind port
        """
        try:
            import uvicorn
        except ImportError:
            raise ImportError(
                "uvicorn is required to run the A2A server. It ships in the "
                "optional [a2a] extra: run with 'uv run --extra a2a ...', as "
                "the README documents."
            )

        uvicorn.run(self.build(), host=host, port=port)


# ============================================================================
# FormalA2AClient - egress hook
# ============================================================================

class FormalA2AClient:
    """
    Sends messages to a remote A2A agent, policy-checked before the network.

    The check runs before any network call: a blocked payload never reaches
    an HTTP request. This is the sender's own enforcement; the
    receiver checks the same message again against its own history, because
    the callee does not trust the caller's enforcement. The reply is checked
    by the receiver on its way out, not again here on arrival.

    Usage:
        client = FormalA2AClient("customer", "hotel_agent", monitor)
        async with httpx.AsyncClient() as hx:
            await client.connect("http://127.0.0.1:8000", hx)
            allowed, result = await client.send({"message_type": ..., ...})
            await client.close()
    """

    def __init__(self, agent_id: str, peer_id: str, monitor: MessageMonitor):
        """
        Args:
            agent_id: This agent's id (the sender)
            peer_id: The remote agent's id (the recipient in send_X events)
            monitor: MessageMonitor holding the enforcer
        """
        self.agent_id = agent_id
        self.peer_id = peer_id
        self.monitor = monitor
        self._client = None

    async def connect(self, base_url: str, httpx_client) -> None:
        """
        Resolve the peer's agent card and build the SDK client.

        The card is checked against peer_id before the client exists, so a URL
        that answers as some other agent is refused rather than addressed.
        peer_id is the recipient argument of every send_X event this client
        emits, and a recipient-keyed policy is only meaningful if that name is
        the agent actually reached. Like the sender's "from" field, the card is
        self-asserted and NOT authenticated; the check binds the two claims to
        each other, and authentication belongs in the SDK's security schemes.

        Args:
            base_url: Base URL of the remote agent
            httpx_client: httpx.AsyncClient used for card fetch and RPC

        Raises:
            ValueError: If the card names an agent other than peer_id
        """
        # create_client hands its card verifier the parsed card and lets the
        # exception through, so this is the hook that sees the card before the
        # client exists. It checks the name, not the card's signatures.
        def verify_peer(card: AgentCard) -> None:
            if card.name != self.peer_id:
                raise ValueError(
                    f"agent card at {base_url} names '{card.name}', not the "
                    f"peer_id '{self.peer_id}' this client's events are keyed by"
                )

        self._client = await create_client(
            base_url,
            ClientConfig(httpx_client=httpx_client, streaming=False),
            signature_verifier=verify_peer,
        )

    async def send(self, payload: dict) -> tuple[bool, str]:
        """
        Check a message, then send it if the policy allows.

        Args:
            payload: Message dict with a 'message_type'

        Returns:
            (accepted, result) - the reply text when the message went through,
            otherwise the reason. False covers both ends: this agent's own
            policy blocked it (nothing was sent and nothing recorded), or the
            peer's policy did, which the peer reports as a non-completed task.

        Raises:
            RuntimeError: If connect() has not been called. Checked before the
                policy check, so a send that cannot reach the wire records
                nothing: the history is what was sent, not what was intended.
        """
        if self._client is None:
            raise RuntimeError("connect() must be called before send()")

        allowed, reason, payload = await self.monitor.check(
            self.agent_id, self.peer_id, payload
        )
        if not allowed:
            return False, reason

        body = dict(payload)
        body[FROM_FIELD] = self.agent_id
        request = SendMessageRequest(
            message=new_text_message(json.dumps(body), role=Role.ROLE_USER)
        )

        chunks = []
        final_task = None
        async for response in self._client.send_message(request):
            if response.HasField("task"):
                final_task = response.task
            text = get_stream_response_text(response)
            if text:
                chunks.append(text)

        if final_task is not None and (
            final_task.status.state != TaskState.TASK_STATE_COMPLETED
        ):
            # The peer mediates independently; its refusal is not our success.
            return False, get_message_text(final_task.status.message) or "rejected by peer"

        return True, "\n".join(chunks)

    async def close(self) -> None:
        """Close the SDK client."""
        if self._client is not None:
            await self._client.close()
            self._client = None
