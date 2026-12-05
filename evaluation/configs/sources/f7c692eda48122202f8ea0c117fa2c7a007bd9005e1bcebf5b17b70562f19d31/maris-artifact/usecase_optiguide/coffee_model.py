"""
Coffee Supply Chain Optimization Model - Gurobi Source Code

This module contains the Gurobi optimization model for the coffee supply chain,
along with supplier data used by OptiGuide.

The model is DYNAMIC - supplier data is injected at runtime via get_supplier_data,
which is protected by consent policies.
"""

# ============================================================================
# Simulated Database (represents external data source)
# In production, this would be a real database query
# ============================================================================
SUPPLIER_DATABASE = {
    'supplier1': {'capacity': 150, 'shipping_costs': {'roastery1': 5, 'roastery2': 4}},
    'supplier2': {'capacity': 50, 'shipping_costs': {'roastery1': 6, 'roastery2': 3}},
    'supplier3': {'capacity': 100, 'shipping_costs': {'roastery1': 2, 'roastery2': 7}},
}


# ============================================================================
# Gurobi Model Template (NO hardcoded supplier data)
# Supplier data is injected via # SUPPLIER_DATA_INJECTION marker
# ============================================================================
COFFEE_SOURCE_CODE_TEMPLATE = '''
import time
from gurobipy import GRB, Model

# SUPPLIER_DATA_INJECTION

# Fixed data (cafes, roasteries - not protected by consent)
roasting_cost_light = {'roastery1': 3, 'roastery2': 5}
roasting_cost_dark = {'roastery1': 5, 'roastery2': 6}

shipping_cost_from_roastery_to_cafe = {
    ('roastery1', 'cafe1'): 5,
    ('roastery1', 'cafe2'): 3,
    ('roastery1', 'cafe3'): 6,
    ('roastery2', 'cafe1'): 4,
    ('roastery2', 'cafe2'): 5,
    ('roastery2', 'cafe3'): 2
}

light_coffee_needed_for_cafe = {'cafe1': 20, 'cafe2': 30, 'cafe3': 40}
dark_coffee_needed_for_cafe = {'cafe1': 20, 'cafe2': 20, 'cafe3': 100}

cafes = list(set(i[1] for i in shipping_cost_from_roastery_to_cafe.keys()))
roasteries = list(set(i[1] for i in shipping_cost_from_supplier_to_roastery.keys()))
suppliers = list(capacity_in_supplier.keys())

# Create a new model
model = Model("coffee_distribution")
model.setParam('OutputFlag', 0)

# OPTIGUIDE DATA CODE GOES HERE

# Create variables
x = model.addVars(shipping_cost_from_supplier_to_roastery.keys(), vtype=GRB.INTEGER, name="x")
y_light = model.addVars(shipping_cost_from_roastery_to_cafe.keys(), vtype=GRB.INTEGER, name="y_light")
y_dark = model.addVars(shipping_cost_from_roastery_to_cafe.keys(), vtype=GRB.INTEGER, name="y_dark")

# Set objective
model.setObjective(
    sum(x[i] * shipping_cost_from_supplier_to_roastery[i]
        for i in shipping_cost_from_supplier_to_roastery.keys()) +
    sum(roasting_cost_light[r] * y_light[r, c] + roasting_cost_dark[r] * y_dark[r, c]
        for r, c in shipping_cost_from_roastery_to_cafe.keys()) +
    sum((y_light[j] + y_dark[j]) * shipping_cost_from_roastery_to_cafe[j]
        for j in shipping_cost_from_roastery_to_cafe.keys()),
    GRB.MINIMIZE
)

# Conservation of flow constraint
for r in set(i[1] for i in shipping_cost_from_supplier_to_roastery.keys()):
    model.addConstr(
        sum(x[i] for i in shipping_cost_from_supplier_to_roastery.keys() if i[1] == r) ==
        sum(y_light[j] + y_dark[j] for j in shipping_cost_from_roastery_to_cafe.keys() if j[0] == r),
        f"flow_{r}"
    )

# Add supply constraints
for s in set(i[0] for i in shipping_cost_from_supplier_to_roastery.keys()):
    model.addConstr(
        sum(x[i] for i in shipping_cost_from_supplier_to_roastery.keys() if i[0] == s) <= capacity_in_supplier[s],
        f"supply_{s}"
    )

# Add demand constraints
for c in set(i[1] for i in shipping_cost_from_roastery_to_cafe.keys()):
    model.addConstr(
        sum(y_light[j] for j in shipping_cost_from_roastery_to_cafe.keys() if j[1] == c) >= light_coffee_needed_for_cafe[c],
        f"light_demand_{c}"
    )
    model.addConstr(
        sum(y_dark[j] for j in shipping_cost_from_roastery_to_cafe.keys() if j[1] == c) >= dark_coffee_needed_for_cafe[c],
        f"dark_demand_{c}"
    )

# Optimize model
model.optimize()
m = model

# OPTIGUIDE CONSTRAINT CODE GOES HERE

# Solve
m.update()
model.optimize()

if m.status == GRB.OPTIMAL:
    print(f'Optimal cost: {m.objVal}')
else:
    print("Not solved to optimality. Optimization status:", m.status)
'''


def build_model_code(supplier_data: dict) -> str:
    """
    Build the Gurobi model code with injected supplier data.

    Args:
        supplier_data: Dict of supplier_id -> {capacity, shipping_costs}
                      e.g., {'supplier1': {'capacity': 150, 'shipping_costs': {'roastery1': 5, ...}}}

    Returns:
        Complete Python code string ready to execute
    """
    # Build capacity dict
    capacity_lines = []
    for sid, data in supplier_data.items():
        capacity_lines.append(f"    '{sid}': {data['capacity']},")
    capacity_code = "capacity_in_supplier = {\n" + "\n".join(capacity_lines) + "\n}"

    # Build shipping cost dict
    shipping_lines = []
    for sid, data in supplier_data.items():
        for roastery, cost in data['shipping_costs'].items():
            shipping_lines.append(f"    ('{sid}', '{roastery}'): {cost},")
    shipping_code = "shipping_cost_from_supplier_to_roastery = {\n" + "\n".join(shipping_lines) + "\n}"

    # Combine into injection block
    injection_code = f"# Supplier data (fetched via get_supplier_data with consent)\n{capacity_code}\n\n{shipping_code}"

    # Replace marker in template
    return COFFEE_SOURCE_CODE_TEMPLATE.replace("# SUPPLIER_DATA_INJECTION", injection_code)


# ============================================================================
# Example Q&A for Writer prompt
# ============================================================================
EXAMPLE_QA = """
Question: What if we prohibit shipping from supplier1 to roastery2?
Answer Code:
```python
model.addConstr(x['supplier1', 'roastery2'] == 0, "prohibit_supplier1_roastery2")
```

Question: What if the capacity of supplier1 is reduced to 100?
Answer Code:
```python
capacity_in_supplier['supplier1'] = 100
```
"""


def get_baseline_source_code() -> str:
    """
    Get baseline source code with all supplier data for Writer context.
    This shows the Writer what the model looks like with full data.
    """
    return build_model_code(SUPPLIER_DATABASE)
