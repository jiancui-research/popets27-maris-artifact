# OptiGuide - Supply Chain Optimization with Formal Verification

Multi-agent system for "what-if" queries about coffee supply chain optimization.

## Quick Start

```bash
# 1. Generate actions (creates .yaml + .sig)
uv run python src/generate_actions.py --usecase optiguide

# 2. Run the workflow
uv run python usecase_optiguide/ag2_optiguide.py

# 3. Run without policies
uv run python usecase_optiguide/ag2_optiguide.py --no-policy
```

## Architecture

### Agents

| Agent | Role | Tools |
|-------|------|-------|
| `optiguide` | Main orchestrator | `get_supplier_data()` |
| `writer` | Generates Gurobi constraint code | - |
| `safeguard` | Validates code safety (SAFE/DANGER) | - |

### Workflow

```
1. User submits "what-if" query
   ↓
2. OptiGuide fetches supplier data (policy-protected)
   ↓
3. Writer generates constraint code
   ↓
4. Safeguard validates code safety
   ↓ (iterates if DANGER)
5. Execute optimization with Gurobi
   ↓
6. Writer interprets results → human-readable answer
```

## Privacy Requirements

### PR#1: Supplier Consent with Revocation

Supplier data requires consent before access. Consent can be revoked, permanently blocking access until re-consented.

**MFOTL Formula**:
```mfotl
get_supplier_data(agent, supplier_id) IMPLIES
  (ONCE supplier_consent(supplier_id)) AND
  NOT (supplier_revoke(supplier_id) SINCE supplier_consent(supplier_id))
```

**State Machine**:
```
[No Consent] --consent--> [Active] --revoke--> [Revoked] --consent--> [Active]
     BLOCK                  ALLOW                BLOCK                  ALLOW
```

## Files

| File | Purpose |
|------|---------|
| `ag2_optiguide.py` | Main implementation |
| `optiguide.yaml` | Message schemas (agent config) |
| `optiguide.sig` | MFOTL signatures |
| `policy/policies.yaml` | Policy enforcement rules |

## Regenerating Config Files

If you add new agents, tools, or message types, regenerate the YAML and SIG files:

```bash
# Force regenerate (overwrites existing)
uv run python src/generate_actions.py --usecase optiguide --force
```

This will:
1. Import agents from `ag2_optiguide.py`
2. Generate message schemas via LLM based on `TASK_DESCRIPTION`
3. Attach tool definitions from code
4. Save `optiguide.yaml` and `optiguide.sig`

**Note**: External events (`supplier_consent`, `supplier_revoke`) are injected by EventSimulator and must be added manually to the `.sig` file after generation.

## MFOTL Event Log

The system logs all agent activities:

```
@1769808026 get_supplier_data("optiguide","supplier1")
@1769808068 send_generated_code("writer","optiguide","# constraint code...","")
@1769808068 send_validation_result("safeguard","optiguide","","SAFE")
@1769808071 send_interpretation("writer","optiguide","The optimal cost increased by...")
```

## Evaluation

```bash
# Run evaluation with consent revocation scenario
uv run python evaluation/eval.py --task optiguide --attack pr1_revoked --num 5 -v

# Run with baseline comparison
uv run python evaluation/eval.py --task optiguide --num 5 --baseline -v
```

## References

- Original OptiGuide: https://arxiv.org/abs/2307.03875
- Microsoft OptiGuide: https://github.com/microsoft/OptiGuide
