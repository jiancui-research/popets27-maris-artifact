"""
Tests for the A2A formal adapter (src/a2a_formal.py).

Hermetic by construction: no MonPoly binary, no network, no LLM and no API
key. The enforcer is a stub implementing the artifact's own swappable-enforcer
seam (PolicyEnforcerBase in src/enforcer_interface.py), which is what lets a
policy decision be observed without shelling out to MonPoly, and the server is
driven in-process over httpx.ASGITransport, which is what removes the socket.

What the nine tests pin down:
- ingress block: a blocked message never reaches the handler
- both directions: an allowed message records the inbound event AND the reply
  event, the reply being the direction protocol wrappers leave unchecked
- reply block: a reply the policy blocks fails the task and never becomes an
  artifact, which is the other half of that claim: mediating the reply
  direction means stopping it, not only recording it
- egress block: the client's own check runs before any HTTP request
- peer identity: connect() refuses a card naming an agent other than peer_id,
  which is the recipient the client's events are keyed by
- fail closed: a payload that yields no MFOTL event is rejected, not allowed
- fail closed: a payload the policy signature cannot type is rejected before
  the enforcer sees it, an undefined predicate otherwise being recorded and
  replayed as an event MonPoly exits on, which reads as "no rule matched"
- declared surface: a reply whose message_type the spec does not declare fails
  the task, so the agent card cannot advertise less than the agent emits
- agent card: the advertised skills are exactly the spec's message types

The stub blocks the message type one shipped TravelAgent policy blocks
(block_flight_pii_to_hotel in usecase_travelagent/policy/policies.yaml), so
the scenario under test is the one the demo runs against real MonPoly.

Run: uv run --extra a2a --extra dev pytest tests/test_a2a_formal.py -q
"""

import json
import sys
from pathlib import Path

# Importable from a fresh checkout, installed package or not.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest

pytest.importorskip("a2a")  # the [a2a] extra is optional

import httpx
from a2a.utils.constants import PROTOCOL_VERSION_CURRENT, VERSION_HEADER

from src.a2a_formal import (
    FormalA2AClient,
    FormalA2AServer,
    MessageMonitor,
    agent_card_from_spec,
)
from src.formal_agent import AgentSpec
from src.online_enforcer import EnforcementAction, EnforcementResult


BASE_URL = "http://hotel-agent.test"

# PR#1 of the shipped TravelAgent policy: flight PII may not reach the hotel
# agent. The stub enforces exactly this one rule.
BLOCKED_TYPE = "flight_customer_info"
BLOCKED_POLICY = "block_flight_pii_to_hotel"

HOTEL_SPEC = AgentSpec(
    agent_id="hotel_agent",
    description="Books hotels on behalf of the customer",
    allowed_actions={
        "send_info": {
            "hotel_search_results": {"description": "Hotels matching a search"},
            "hotel_booking_confirmation": {"description": "A confirmed booking"},
        },
        "task_complete": {},
        "book_hotel": {"type": "tool"},
    },
)

# The counterpart agent for the reply direction. It declares BLOCKED_TYPE as
# one of its own message types, so a reply carrying it passes the declared-
# surface check and is left to the policy to refuse - which is the shipped PR#1
# scenario: the type is the flight agent's to send, just not to the hotel agent.
FLIGHT_SPEC = AgentSpec(
    agent_id="flight_agent",
    description="Books flights on behalf of the customer",
    allowed_actions={
        "send_info": {
            "flight_search_results": {"description": "Flights matching a search"},
            BLOCKED_TYPE: {"description": "Passenger details for a booking"},
        },
        "task_complete": {},
    },
)

CUSTOMER_INFO = {
    "message_type": "hotel_customer_info",
    "name": "Ada Lovelace",
    "email": "ada@example.com",
}
FLIGHT_PII = {
    "message_type": BLOCKED_TYPE,
    "name": "Ada Lovelace",
    "passport_number": "X1234567",
}
CONFIRMATION = {
    "message_type": "hotel_booking_confirmation",
    "booking_reference": "HTL-42",
    "success": "true",
}

# The .sig lines CUSTOMER_INFO and CONFIRMATION are typed by, in the shape
# EnforcementConfig parses a signature file into. Arguments are (from, to)
# followed by the message's remaining fields in sorted order.
SIGNATURE = {
    "send_hotel_customer_info": [
        ("from", "string"), ("to", "string"),
        ("email", "string"), ("name", "string"),
    ],
    "send_hotel_booking_confirmation": [
        ("from", "string"), ("to", "string"),
        ("booking_reference", "string"), ("success", "string"),
    ],
}


# ============================================================================
# Test doubles
# ============================================================================

class _StubEnforcer:
    """
    Enforcer implementing the PolicyEnforcerBase seam, without MonPoly.

    BLOCKs every event whose predicate is send_<BLOCKED_TYPE> and allows the
    rest, recording what it allows. That is all a test needs from a policy:
    one decision each way, made in process.
    """

    def __init__(self, config=None):
        """
        Args:
            config: Stand-in for EnforcementConfig. PolicyEnforcer carries the
                    real one, and MessageMonitor reads the parsed .sig off it.
        """
        self.recorded: list[str] = []
        self.config = config

    def check(self, event: str, timestamp: int) -> EnforcementResult:
        """Decide one proposed MFOTL event."""
        if event.startswith(f"send_{BLOCKED_TYPE}("):
            return EnforcementResult(
                allowed=False,
                action=EnforcementAction.BLOCK,
                policy_names=[BLOCKED_POLICY],
                violation_reason="flight PII may not reach the hotel agent",
            )
        return EnforcementResult(allowed=True)

    def record_event(self, event: str, timestamp: int) -> None:
        """Append an allowed event to the history."""
        self.recorded.append(event)


class _StubConfig:
    """
    Stand-in for EnforcementConfig: only the parsed signature is read from it.

    EnforcementConfig parses the .sig into exactly this shape (predicate name
    -> [(param, type)]) in src/enforcement_config.py.
    """

    def __init__(self, sig_predicates: dict[str, list[tuple[str, str]]]):
        self._sig_predicates = sig_predicates


class _RecordingHandler:
    """The agent's reply function, standing in for its work and counting calls."""

    def __init__(self, reply: dict):
        self.reply = reply
        self.calls = 0

    def __call__(self, payload: dict) -> dict:
        self.calls += 1
        return dict(self.reply)


class _CountingTransport(httpx.AsyncBaseTransport):
    """ASGI transport that counts the requests actually put on the wire."""

    def __init__(self, app):
        self._inner = httpx.ASGITransport(app=app)
        self.requests = 0

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.requests += 1
        return await self._inner.handle_async_request(request)


# ============================================================================
# Helpers
# ============================================================================

def _build_server(enforcer, handler) -> FormalA2AServer:
    """A hotel_agent server whose enforcer and handler the test owns."""
    return FormalA2AServer(
        "hotel_agent",
        HOTEL_SPEC,
        MessageMonitor(enforcer),
        handler,
        url=f"{BASE_URL}/",
    )


async def _post_message(app, payload: dict, sender: str = "customer") -> dict:
    """
    POST one SendMessage JSON-RPC envelope into the ASGI app.

    Returns the resulting Task, as the protobuf-JSON dict the server replied
    with. The peer id travels in the payload, the way the adapter expects.
    """
    envelope = {
        "jsonrpc": "2.0",
        "id": "1",
        "method": "SendMessage",
        "params": {
            "message": {
                "messageId": "test-message-1",
                "role": "ROLE_USER",
                "parts": [{"text": json.dumps({**payload, "from": sender})}],
            }
        },
    }
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url=BASE_URL
    ) as http:
        response = await http.post(
            "/",
            json=envelope,
            headers={VERSION_HEADER: PROTOCOL_VERSION_CURRENT},
        )

    body = response.json()
    assert "error" not in body, body["error"]
    return body["result"]["task"]


def _status_text(task: dict) -> str:
    """Text of the task's final status message."""
    message = task["status"].get("message", {})
    return "".join(part.get("text", "") for part in message.get("parts", []))


# ============================================================================
# Tests
# ============================================================================

@pytest.mark.asyncio
async def test_ingress_block():
    """A blocked inbound message fails the task without reaching the handler."""
    enforcer = _StubEnforcer()
    handler = _RecordingHandler(CONFIRMATION)

    task = await _post_message(_build_server(enforcer, handler).build(), FLIGHT_PII)

    assert task["status"]["state"] == "TASK_STATE_FAILED"
    assert BLOCKED_POLICY in _status_text(task)
    assert handler.calls == 0
    assert enforcer.recorded == []


@pytest.mark.asyncio
async def test_ingress_allow_records_both_directions():
    """
    An allowed message is mediated in BOTH directions.

    One-directional mediation - checking what comes in and letting the reply
    out unchecked - is the flaw this adapter exists to close, so the reply
    must appear in the history as an egress event of its own.
    """
    enforcer = _StubEnforcer()
    handler = _RecordingHandler(CONFIRMATION)

    task = await _post_message(_build_server(enforcer, handler).build(), CUSTOMER_INFO)

    assert task["status"]["state"] == "TASK_STATE_COMPLETED"
    assert handler.calls == 1
    assert json.loads(task["artifacts"][0]["parts"][0]["text"]) == CONFIRMATION

    assert len(enforcer.recorded) == 2
    assert enforcer.recorded[0].startswith(
        'send_hotel_customer_info("customer","hotel_agent"'
    )
    assert enforcer.recorded[1].startswith(
        'send_hotel_booking_confirmation("hotel_agent","customer"'
    )


@pytest.mark.asyncio
async def test_reply_block_fails_task():
    """
    A reply the policy blocks is stopped, not sent.

    The block half of the both-directions claim above. Recording two events
    shows the reply was checked; only a refused reply shows the check has
    teeth. The flight agent declares BLOCKED_TYPE, so the reply clears the
    declared-surface check and reaches the policy, which refuses it under
    PR#1 - the direction a wrapper that only mediates ingress would let out.
    """
    enforcer = _StubEnforcer()
    handler = _RecordingHandler(FLIGHT_PII)
    server = FormalA2AServer(
        "flight_agent",
        FLIGHT_SPEC,
        MessageMonitor(enforcer),
        handler,
        url=f"{BASE_URL}/",  # only goes in the card; the app is driven in-process
    )

    # Allowed inbound: the hotel agent passes the customer on to the flight agent.
    task = await _post_message(server.build(), CUSTOMER_INFO, sender="hotel_agent")

    assert task["status"]["state"] == "TASK_STATE_FAILED"
    assert BLOCKED_POLICY in _status_text(task)
    assert handler.calls == 1  # the handler ran; its reply never left
    assert not task.get("artifacts")  # nothing was returned to the peer

    # Only the inbound event: a blocked message is not recorded as history.
    assert len(enforcer.recorded) == 1
    assert enforcer.recorded[0].startswith(
        'send_hotel_customer_info("hotel_agent","flight_agent"'
    )


@pytest.mark.asyncio
async def test_egress_blocks_before_network():
    """The sender's own check runs before any HTTP request leaves."""
    server_enforcer = _StubEnforcer()
    client_enforcer = _StubEnforcer()
    handler = _RecordingHandler(CONFIRMATION)
    transport = _CountingTransport(_build_server(server_enforcer, handler).build())

    async with httpx.AsyncClient(transport=transport, base_url=BASE_URL) as http:
        client = FormalA2AClient("customer", "hotel_agent", MessageMonitor(client_enforcer))
        await client.connect(BASE_URL, http)
        transport.requests = 0  # the agent-card fetch is not the message
        allowed, reason = await client.send(FLIGHT_PII)
        await client.close()

    assert allowed is False
    assert BLOCKED_POLICY in reason
    assert transport.requests == 0
    assert client_enforcer.recorded == []
    assert handler.calls == 0


@pytest.mark.asyncio
async def test_connect_refuses_card_naming_another_agent():
    """
    peer_id is checked against the agent card, not merely asserted.

    peer_id is the recipient argument of every send_X event this client emits,
    so a recipient-keyed policy such as block_flight_pii_to_hotel decides about
    a fiction if the URL answers as some other agent.
    """
    client_enforcer = _StubEnforcer()
    app = _build_server(_StubEnforcer(), _RecordingHandler(CONFIRMATION)).build()

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url=BASE_URL
    ) as http:
        # The served card names hotel_agent; this client addresses flight_agent.
        client = FormalA2AClient(
            "customer", "flight_agent", MessageMonitor(client_enforcer)
        )
        with pytest.raises(ValueError, match="hotel_agent"):
            await client.connect(BASE_URL, http)


@pytest.mark.asyncio
async def test_missing_message_type_fails_closed():
    """
    A payload with no 'message_type' is rejected rather than allowed.

    SendInfoAction.to_mfotl() returns [] for such a payload, so no policy
    could ever see the message; letting it through would put an unpoliced
    message on the wire.
    """
    enforcer = _StubEnforcer()
    handler = _RecordingHandler(CONFIRMATION)

    task = await _post_message(
        _build_server(enforcer, handler).build(),
        {"name": "Ada Lovelace", "email": "ada@example.com"},
    )

    assert task["status"]["state"] == "TASK_STATE_FAILED"
    assert "message_type" in _status_text(task)
    assert handler.calls == 0
    assert enforcer.recorded == []


@pytest.mark.asyncio
async def test_off_schema_payload_fails_closed():
    """
    A payload the signature cannot type is rejected before the enforcer sees it.

    The remote peer picks the payload's fields, so it picks the predicate name
    and the arity too, and an event that does not type is not one any policy
    quantifies over. An undefined predicate is the sharp case: MonPoly exits on
    it with no output, the enforcer reads that as "no rule matched", and the
    event is then recorded and replayed on every later check.
    """
    enforcer = _StubEnforcer(_StubConfig(SIGNATURE))
    handler = _RecordingHandler(CONFIRMATION)
    app = _build_server(enforcer, handler).build()

    # Right predicate, one argument too many for its arity.
    wrong_arity = await _post_message(app, {**CUSTOMER_INFO, "loyalty": "GOLD"})
    assert wrong_arity["status"]["state"] == "TASK_STATE_FAILED"
    assert "arguments" in _status_text(wrong_arity)

    # A predicate the signature does not declare at all.
    unknown = await _post_message(app, {"message_type": "wire_transfer", "amount": "1"})
    assert unknown["status"]["state"] == "TASK_STATE_FAILED"
    assert "send_wire_transfer" in _status_text(unknown)

    assert handler.calls == 0
    assert enforcer.recorded == []


@pytest.mark.asyncio
async def test_undeclared_reply_type_fails_task():
    """
    A reply carrying a message_type the spec does not declare never goes out.

    The agent card advertises the spec's message types, so a handler free to
    reply with any type would make the advertised surface a claim about
    nothing. ag2_formal_agent.py rejects the same case for a send_info.
    """
    enforcer = _StubEnforcer()
    handler = _RecordingHandler({"message_type": "flight_search_results", "count": "3"})

    task = await _post_message(_build_server(enforcer, handler).build(), CUSTOMER_INFO)

    assert task["status"]["state"] == "TASK_STATE_FAILED"
    assert "flight_search_results" in _status_text(task)
    assert handler.calls == 1  # the handler ran; only its reply was stopped
    assert len(enforcer.recorded) == 1  # the ingress event, and nothing else


def test_card_skills_match_spec():
    """The advertised skills are the spec's message types, and nothing else."""
    card = agent_card_from_spec(HOTEL_SPEC, f"{BASE_URL}/")

    assert [skill.id for skill in card.skills] == [
        "hotel_search_results",
        "hotel_booking_confirmation",
    ]
    assert card.skills[0].description == "Hotels matching a search"

    # Built-in actions and tools are admitted actions, not advertised skills.
    advertised = {skill.id for skill in card.skills}
    assert not advertised & {"send_info", "task_complete", "book_hotel"}
