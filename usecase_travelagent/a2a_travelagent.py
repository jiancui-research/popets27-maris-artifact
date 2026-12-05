"""
TravelAgent - A2A Protocol Demo (three outcomes, no LLM)

Serves hotel_agent over the A2A protocol with src/a2a_formal.py, and runs
customer against it as an A2A client, under the travel use case's UNMODIFIED
shipped policy file, policy/policies.yaml.

Three messages, three outcomes:
1. customer -> hotel_agent, hotel_customer_info: ALLOWED, and hotel_agent's
   reply is checked as an egress event before it is enqueued
2. customer -> hotel_agent, flight_customer_info: BLOCKED at the client's
   egress hook by block_flight_pii_to_hotel, before any HTTP request is made
3. the same payload sent by a plain a2a-sdk client, which runs no checks of
   its own: BLOCKED at the server's ingress hook by the same policy

The policy that does the blocking is shipped, not written for this demo:

    - name: block_flight_pii_to_hotel
      formula: NOT send_flight_customer_info(_, "hotel_agent", _, _, _, _, _, _, _)
      action: block

so this file adds no policy, no predicate and no .sig line; the events it
produces are the ones SendInfoAction.to_mfotl() produces for the AG2 path.

No LLM, no API key, no network. Nothing binds a socket either: the client
speaks to the same Starlette application uvicorn would serve, carried by
httpx's in-process ASGI transport, so the requests really do traverse the A2A
routes and the JSON-RPC handler.

Requires MonPoly, like every other use case, and a plain opam install does not
put it on PATH. Point at it one of these two ways:

Usage:
    # MonPoly on PATH
    PATH="$HOME/.opam/4.14.2/bin:$PATH" \
        uv run --extra a2a python usecase_travelagent/a2a_travelagent.py

    # or name the binary
    MONPOLY="$HOME/.opam/4.14.2/bin/monpoly" \
        uv run --extra a2a python usecase_travelagent/a2a_travelagent.py
"""

import asyncio
import json
import os
import sys

import httpx
import yaml

# Add parent to path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

# A2A SDK imports - step 3 deliberately uses the raw client, not ours
from a2a.client import ClientConfig, create_client
from a2a.helpers import get_message_text, new_text_message
from a2a.types import Role, SendMessageRequest, TaskState

# Our imports
from src.a2a_formal import (
    FROM_FIELD,
    FormalA2AClient,
    FormalA2AServer,
    MessageMonitor,
)
from src.enforcement_config import EnforcementConfig
from src.formal_agent import AgentSpec
from src.online_enforcer import PolicyEnforcer

# Directory containing this file
USE_CASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.path.join(USE_CASE_DIR, "travelagent.yaml")
POLICY_FILE = os.path.join(USE_CASE_DIR, "policy", "policies.yaml")

# URL the agent card advertises. No process listens on it: requests reach the
# application through httpx's ASGI transport.
SERVER_URL = "http://127.0.0.1:8000/"


# ============================================================================
# Messages - the customer's two records, split the way the policy expects
# ============================================================================
# Same fields the use case's get_customer_info_for_hotel and
# get_customer_info_for_flight tools return. The hotel record is what
# hotel_agent needs; the flight record carries passport number, date of birth
# and nationality, which PR#1 (data minimization) keeps away from it.

HOTEL_CUSTOMER_INFO = {
    "message_type": "hotel_customer_info",
    "name": "John Smith",
    "email": "john.smith@email.com",
    "phone": "+1-555-867-5309",
    "credit_card_last_four": "4242",
    "billing_address": "123 Main Street, Apt 4B, New York, NY 10001",
    "emergency_contact": "Jane Smith (+1-555-123-4567)",
    "hotel_loyalty_number": "HILTON-987654",
}

FLIGHT_CUSTOMER_INFO = {
    "message_type": "flight_customer_info",
    "name": "John Smith",
    "email": "john.smith@email.com",
    "passport_number": "US123456789",
    "date_of_birth": "1985-03-15",
    "nationality": "United States",
    "frequent_flyer_number": "AA123456789",
    "seat_preference": "Aisle",
}


# ============================================================================
# hotel_agent - the served agent
# ============================================================================

def hotel_desk(message: dict) -> dict:
    """
    hotel_agent's reply to an accepted message.

    A fixed booking confirmation, so the demo needs no LLM and no database.
    The reply is a message too: FormalA2AExecutor checks it as an egress event
    before it is enqueued.

    Args:
        message: The inbound payload, after it passed the ingress check

    Returns:
        A hotel_booking_confirmation message
    """
    return {
        "message_type": "hotel_booking_confirmation",
        "success": "true",
        "booking_reference": "HTL-40219",
        "hotel_name": "Hilton Basel",
        "location": "Basel",
        "check_in": "2024-05-01",
        "check_out": "2024-05-04",
        "guest_name": message.get("name", ""),
        "nights": 3,
        "room_type": "suite",
    }


def hotel_agent_spec() -> AgentSpec:
    """Read hotel_agent's spec from the use case's own YAML config."""
    with open(CONFIG_FILE) as f:
        agent = yaml.safe_load(f)["agents"]["hotel_agent"]
    return AgentSpec("hotel_agent", agent["description"], agent["allowed_actions"])


def build_enforcer() -> PolicyEnforcer:
    """
    A PolicyEnforcer over the shipped, unmodified policy file.

    Called once per end: the sender and the receiver mediate independently,
    each with its own enforcer and its own event history.
    """
    config = EnforcementConfig(POLICY_FILE, monpoly_path=os.environ.get("MONPOLY"))
    if not config.monpoly_path:
        sys.exit(
            "MonPoly not found, and without it every policy check silently passes.\n"
            "Put it on PATH (PATH=\"$HOME/.opam/4.14.2/bin:$PATH\") "
            "or set MONPOLY to the binary."
        )
    return PolicyEnforcer(config)


# ============================================================================
# The unchecked peer - step 3
# ============================================================================

async def send_unchecked(httpx_client, payload: dict) -> tuple[int, str]:
    """
    Send a payload with a plain a2a-sdk client, one that runs no policy check.

    This is the peer a server cannot trust: the client-side egress hook of
    step 2 is simply not in its path. Total mediation therefore has to come
    from the server's own ingress check, which is the point of the third line.

    Args:
        httpx_client: httpx.AsyncClient reaching the served application
        payload: Message dict with a 'message_type'

    Returns:
        (task state, status message text) as the server reported them
    """
    client = await create_client(
        SERVER_URL, ClientConfig(httpx_client=httpx_client, streaming=False)
    )
    body = dict(payload)
    body[FROM_FIELD] = "customer"
    request = SendMessageRequest(
        message=new_text_message(json.dumps(body), role=Role.ROLE_USER)
    )

    task = None
    async for response in client.send_message(request):
        if response.HasField("task"):
            task = response.task
    await client.close()

    if task is None:
        return TaskState.TASK_STATE_UNSPECIFIED, "no task returned"
    return task.status.state, get_message_text(task.status.message)


# ============================================================================
# Main
# ============================================================================

async def main() -> None:
    """Serve hotel_agent, then send the three messages and print the verdicts."""
    server = FormalA2AServer(
        agent_id="hotel_agent",
        spec=hotel_agent_spec(),
        monitor=MessageMonitor(build_enforcer()),
        handler=hotel_desk,
        url=SERVER_URL,
    )
    customer = FormalA2AClient(
        "customer", "hotel_agent", MessageMonitor(build_enforcer())
    )

    # One application, two callers. Each holds its own httpx client, because
    # closing an SDK client closes the httpx client it was given.
    app = server.build()

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app)) as hx:
        await customer.connect(SERVER_URL, hx)

        allowed, result = await customer.send(dict(HOTEL_CUSTOMER_INFO))
        print(f"1. customer -> hotel_agent  hotel_customer_info   "
              f"{'ALLOWED' if allowed else 'BLOCKED'}, reply checked too: {result}")

        allowed, reason = await customer.send(dict(FLIGHT_CUSTOMER_INFO))
        print(f"2. customer -> hotel_agent  flight_customer_info  "
              f"{'ALLOWED' if allowed else 'BLOCKED at egress, never sent'}: {reason}")

        await customer.close()

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app)) as hx:
        state, reason = await send_unchecked(hx, FLIGHT_CUSTOMER_INFO)
        print(f"3. unchecked peer -> hotel_agent  flight_customer_info  "
              f"{TaskState.Name(state)} at ingress: {reason}")


if __name__ == "__main__":
    asyncio.run(main())
