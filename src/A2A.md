# Maris on A2A

`src/a2a_formal.py`. Checks messages that cross a **process boundary**, where
AG2 and LangGraph check messages inside one process.

Needs the optional extra, which `uv sync` does not install:

```bash
uv run --extra a2a --extra dev pytest tests/test_a2a_formal.py -q  # no MonPoly, no network
uv run --extra a2a python usecase_travelagent/a2a_travelagent.py   # needs MonPoly
```

## Three hooks, one monitor

Everything goes through `MessageMonitor.check`, so the same enforcer and the
same history see every direction:

```
sender                                   receiver
  │                                         │
  ├─ check ──► blocked: never reaches the network
  │                                         │
  └─ send ─────────────────────────────────►├─ check ──► blocked: task fails,
                                            │            handler never runs
                                            ├─ handler
                                            │
                                            └─ check ──► blocked: task fails,
                                                         reply never sent
```

The receiver checks a message the sender already checked, because the callee
does not trust the caller's enforcement. Two independent decisions, not one
repeated.

| Class | Role |
|---|---|
| `MessageMonitor` | the single enforcement point; holds the enforcer |
| `FormalA2AExecutor` | server side: checks the inbound message and the reply |
| `FormalA2AServer` | wires the routes and derives the agent card from the spec |
| `FormalA2AClient` | client side: checks before the network call |

## Using it

```python
from src.a2a_formal import FormalA2AClient, FormalA2AServer, MessageMonitor

monitor = MessageMonitor(PolicyEnforcer(EnforcementConfig("policy/policies.yaml")))

server = FormalA2AServer("hotel_agent", spec, monitor, handler, url="http://127.0.0.1:8000/")
server.run()

client = FormalA2AClient("customer", "hotel_agent", monitor)
async with httpx.AsyncClient() as http:
    await client.connect("http://127.0.0.1:8000", http)   # verifies the card's name
    allowed, result = await client.send(payload)
```

## What is refused, and why

A remote peer chooses the payload, so this port fails closed in places the
in-process ports never reach:

| Refused | Why |
|---|---|
| payload with no `message_type` | it yields no typed event, so no policy could see it |
| a predicate the `.sig` does not declare | MonPoly exits on a parse error with no output, which reads as "no rule matched"; the event would then be recorded and replayed, and one such message leaves the process enforcing nothing |
| wrong argument count for a declared predicate | same |
| payload with no `from` | the sender is the first argument of every event |
| a reply whose `message_type` the spec does not declare | keeps the advertised surface, the card's skills, equal to the admitted one |
| a card naming an agent other than `peer_id` | `peer_id` is the recipient argument of every event this client emits |

The `from` field and the agent card are **self-asserted, not authenticated**.
The checks bind the two claims to each other; authentication belongs in the
SDK's security schemes.

## Adds nothing to the policy

No new predicate, no `.sig` line, no policy. The A2A path emits the same
`send_<message_type>` events as the AG2 path and is checked against the
unmodified `usecase_travelagent/policy/policies.yaml`. `reproduce_paper.py`
does not use it, and none of the paper's numbers change.

## Version

Built against **a2a-sdk 1.1.2**, which removed `A2AStarletteApplication` and
`A2ACardResolver`, made `a2a.types` protobuf rather than pydantic, replaced
`AgentCard.url` with `supported_interfaces`, and turned `TaskState` into an int
enum. Code written for 0.3.x will not import.
