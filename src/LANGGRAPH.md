# Maris on LangGraph

`src/langgraph_formal.py`. Same `PolicyEnforcer` as the AG2 port, different
hook points: LangGraph has nodes and edges where AG2 has agents and a group
chat.

Worked example: `usecase_hospitalgpt_langgraph/`.

## What hooks where

| Class | Wraps | Checks |
|---|---|---|
| `FormalStateGraph` | `StateGraph` | assembles the graph and threads the enforcer into everything below |
| `FormalNode` | a node function | validates the LLM's output against the node's YAML schema, with typed retries |
| `FormalToolNode` | a `ToolNode` | turns the tool call into an MFOTL predicate and checks it **before** the tool runs |
| `EdgeMonitor` | an edge | logs the transition as a `send_X` event |

`MFOTLLogger` turns each of these into predicates and keeps the history the
enforcer evaluates against.

## Building a graph

```python
from src.enforcement_config import EnforcementConfig
from src.langgraph_formal import FormalStateGraph
from src.online_enforcer import PolicyEnforcer

enforcer = PolicyEnforcer(EnforcementConfig("policy/policies.yaml"))

formal = FormalStateGraph(
    config=config,            # the same YAML the AG2 port reads
    enforcer=enforcer,        # one enforcer for the whole graph
    state_schema=HospitalState,
)

formal.add_node("data_analyst", data_analyst_func, model)
formal.add_tools("data_analyst", data_analyst_tools, "data_analyst_tools")
formal.add_edge("data_analyst_tools", "data_analyst")

graph = formal.compile()      # a normal compiled LangGraph
```

One enforcer for the graph, not one per node: a temporal policy such as
"outreach only after a recent query" is only meaningful over a single history.

## Writing the policy

Same file format as AG2, and the same shape of formula. State the requirement,
and the enforcer checks its negation to find a violation:

```yaml
sig_file: ../hospitalgpt.sig
policies:
  - name: query_before_outreach
    action: block
    formula: |
      send_outreach_messages(agent, template, patients) IMPLIES (EXISTS analyst, condition, max_age, min_age. ONCE[0,3600] get_patients_by_condition(analyst, condition, max_age, min_age))
```

Two mistakes worth naming, because both fail quietly rather than loudly:

- **Writing the violation pattern instead of the requirement.** A `block`
  policy is evaluated negated, so `outreach AND NOT ONCE query` inverts the
  check and the policy never fires.
- **Using `warn` for a temporal policy.** `warn` and `mask` are evaluated
  against the proposed event alone, with no history, so a `ONCE` can never be
  satisfied and the rule fires on everything.

## Limits

- **Static conversation mode only.** LangGraph's control flow is the graph, so
  there is no dynamic speaker selection to mediate. That is what the paper
  reports for this port.
- **`EdgeMonitor` logs conditional edges; it does not stop them.** It computes
  the verdict and records it, and the transition proceeds. Enforcement on this
  port is at the node and tool boundaries.
- **`mask` is not applied here.** A masking policy degrades to allow-in-full on
  this port; use `block` if the policy must hold.
