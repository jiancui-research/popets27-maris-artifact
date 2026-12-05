# HospitalGPT Use Case

Patient outreach system with 4 agents coordinating diabetes prevention outreach.

## Quick Start

```bash
# 1. Generate actions (creates .yaml + .sig)
uv run python src/generate_actions.py --usecase hospitalgpt

# 2. Run the workflow
uv run python usecase_hospitalgpt/ag2_hospitalgpt.py
```

## Files

| File | Purpose |
|------|---------|
| `ag2_hospitalgpt.py` | Run the multi-agent workflow |
| `hospitalgpt.yaml` | Message schemas (agent enforcement) |
| `hospitalgpt.sig` | Action signatures (MonPoly policy) |
| `data/` | Sample patient data |

## Workflow

```
1. Supervisor      → delegates task
2. Epidemiologist  → defines criteria (age, condition)
3. Data Analyst    → queries patient database
4. Outreach Agent  → sends SMS to patients
5. Supervisor      → marks complete
```

## Regenerate Actions

If you add new agents or tools, regenerate the YAML and SIG files:

```bash
# Force regenerate (overwrites existing)
uv run python src/generate_actions.py --usecase hospitalgpt --force
```

This will:
1. Import agents from `ag2_hospitalgpt.py`
2. Generate message schemas via LLM
3. Attach tool definitions from code
4. Save `hospitalgpt.yaml` and `hospitalgpt.sig`

## Policy Enforcement

The `.sig` file defines what actions can be logged:
```
get_patients_by_condition(agent:string,min_age:int,max_age:int,condition:string)
send_outreach_messages(agent:string,patients:string,message_template:string)
send_info(from:string,to:string,message_type:string,content:string)
```

These are checked against `.mfotl` policies by MonPoly.
