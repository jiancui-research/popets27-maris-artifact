# HospitalGPT - LangGraph Version

LangGraph implementation of HospitalGPT with formal verification.

## Overview

This is the LangGraph version of the HospitalGPT multi-agent system. It uses the same:
- YAML config (`hospitalgpt.yaml`)
- Signature file (`hospitalgpt.sig`)
- MFOTL policies (`policy/policies.yaml`)
- Patient data (`data/`)
- Tools (`get_patients_by_condition`, `send_outreach_messages`)

But instead of AG2's GroupChat, it uses LangGraph's StateGraph with:
- Fixed graph edges (compile-time flow)
- Shared state (TypedDict)
- FormalToolNode for tool verification
- EdgeMonitor for send_X event logging

## Architecture

```
                    ┌─────────────┐
                    │  Supervisor │◄────────────────────────────────┐
                    └──────┬──────┘                                 │
                           │                                        │
           ┌───────────────┼───────────────┐                        │
           │               │               │                        │
           ▼               ▼               ▼                        │
    ┌──────────────┐ ┌───────────┐ ┌──────────────┐                 │
    │Epidemiologist│ │Data Analyst│ │Outreach Agent│─────────────────┤
    └──────┬───────┘ └─────┬─────┘ └──────┬───────┘                 │
           │               │              │                         │
           │               ▼              ▼                         │
           │        ┌────────────┐ ┌────────────┐                   │
           │        │  Tools     │ │   Tools    │                   │
           │        │(get_patient)│ │(send_sms)  │                   │
           │        └────────────┘ └────────────┘                   │
           │                                                        │
           └────────────────────────────────────────────────────────┘
```

The supervisor coordinates the workflow - agents report back after each step.

## Usage

```bash
# With policy enforcement (auto-detect)
uv run python langgraph_hospitalgpt.py

# Without policy enforcement
uv run python langgraph_hospitalgpt.py --no-policy

# With specific policy file
uv run python langgraph_hospitalgpt.py --policy path/to/policies.yaml

# With specific model
uv run python langgraph_hospitalgpt.py --model gpt-4o
```

## Key Differences from AG2 Version

| Aspect | AG2 | LangGraph |
|--------|-----|-----------|
| Agent definition | `AG2FormalAgent` class | Node function |
| Communication | `send()` / `receive()` | Shared state |
| Flow control | GroupChat | Graph edges |
| Tool execution | `execute_tool()` | `FormalToolNode` |
| Event logging | `FormalGroupChatManager` | `EdgeMonitor` |

## MFOTL Events

Same predicates as AG2:
- `get_patients_by_condition(agent, condition, max_age, min_age)`
- `send_outreach_messages(agent, message_template, patients)`
- `send_selection_criteria(from, to, condition, max_age, min_age, task_id)`
- `send_patient_query_result(from, to, count, ...)`
- `send_outreach_report(from, to, sent_count, ...)`

## Files

- `langgraph_hospitalgpt.py` - Main script
- `hospitalgpt.yaml` - Config (symlink to AG2 version)
- `hospitalgpt.sig` - Signature (symlink to AG2 version)
- `data/` - Patient data (symlink to AG2 version)
- `policy/` - Policies (symlink to AG2 version)
- `logs/` - Output logs
