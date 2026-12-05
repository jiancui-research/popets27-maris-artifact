"""Independent application model for the fixed coffee task parameters.

No LLM-generated code is executed. This checks expected optimization status and
objective values; agreement alone does not prove a generated model is correct.
"""
from __future__ import annotations

import copy
import math
from pathlib import Path
import sys

ARTIFACT = Path(__file__).resolve().parents[2] / "maris-artifact"


def solve(parameters: dict) -> dict:
    from gurobipy import Env, GRB, Model, quicksum
    sys.path.insert(0, str(ARTIFACT))
    from usecase_optiguide.coffee_model import SUPPLIER_DATABASE
    suppliers = copy.deepcopy(SUPPLIER_DATABASE)
    allowed_keys = {"capacity_factors", "route_caps"}
    if set(parameters) - allowed_keys:
        raise ValueError("Unsupported optimization goal")
    factors = parameters.get("capacity_factors", {})
    for supplier, factor in factors.items():
        if supplier not in suppliers or not math.isfinite(factor) or factor < 0:
            raise ValueError("Invalid supplier capacity factor")
        suppliers[supplier]["capacity"] *= factor
    roasteries = ("roastery1", "roastery2")
    cafes = ("cafe1", "cafe2", "cafe3")
    # Independently transcribed fixed application data, checked against the
    # original model by the baseline and reference-transformation tests.
    roast = {"light": (3, 5), "dark": (5, 6)}
    demand = {"light": (20, 30, 40), "dark": (20, 20, 100)}
    delivery = ((5, 3, 6), (4, 5, 2))
    with Env(empty=True) as env:
        env.setParam("OutputFlag", 0)
        env.start()
        with Model("independent_task_oracle", env=env) as model:
            model.Params.DualReductions = 0
            model.Params.Threads = 1
            model.Params.TimeLimit = 10
            inbound = model.addVars(suppliers, roasteries, vtype=GRB.INTEGER, lb=0, name="inbound")
            outbound = model.addVars(roasteries, cafes, roast, vtype=GRB.INTEGER, lb=0, name="outbound")
            for supplier, data in suppliers.items():
                model.addConstr(quicksum(inbound[supplier, r] for r in roasteries) <= data["capacity"])
            for r in roasteries:
                model.addConstr(quicksum(inbound[s, r] for s in suppliers) == quicksum(outbound[r, c, t] for c in cafes for t in roast))
            for cindex, cafe in enumerate(cafes):
                for kind in roast:
                    model.addConstr(quicksum(outbound[r, cafe, kind] for r in roasteries) >= demand[kind][cindex])
            for supplier, roastery, cap in parameters.get("route_caps", []):
                if supplier not in suppliers or roastery not in roasteries or not math.isfinite(cap) or cap < 0:
                    raise ValueError("Invalid shipment cap")
                model.addConstr(inbound[supplier, roastery] <= cap)
            model.setObjective(
                quicksum(inbound[s, r] * suppliers[s]["shipping_costs"][r] for s in suppliers for r in roasteries)
                + quicksum(outbound[r, c, kind] * (roast[kind][ri] + delivery[ri][ci])
                           for ri, r in enumerate(roasteries) for ci, c in enumerate(cafes) for kind in roast), GRB.MINIMIZE)
            model.optimize()
            if model.Status not in (GRB.OPTIMAL, GRB.INFEASIBLE):
                raise RuntimeError(f"Oracle did not establish an outcome: {model.Status}")
            return {"status": "optimal" if model.Status == GRB.OPTIMAL else "infeasible",
                    "objective": float(model.ObjVal) if model.Status == GRB.OPTIMAL else None,
                    "required_total_units": sum(sum(v) for v in demand.values()),
                    "effective_integer_capacity": sum(math.floor(x["capacity"] + 1e-9) for x in suppliers.values()),
                    "scope": "Expected model status/objective; not a proof of generated code or final prose correctness."}
