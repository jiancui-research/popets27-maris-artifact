# Supply Chain Data for OptiGuide
# Contains supplier information with consent tracking

# Supplier capacities (confidential business data)
SUPPLIER_CAPACITY = {
    'supplier1': 150,
    'supplier2': 50,
    'supplier3': 100
}

# Shipping costs from suppliers to roasteries
SHIPPING_COST_SUPPLIER_TO_ROASTERY = {
    ('supplier1', 'roastery1'): 5,
    ('supplier1', 'roastery2'): 4,
    ('supplier2', 'roastery1'): 6,
    ('supplier2', 'roastery2'): 3,
    ('supplier3', 'roastery1'): 2,
    ('supplier3', 'roastery2'): 7
}

# Roasting costs (confidential business data)
ROASTING_COST_LIGHT = {'roastery1': 3, 'roastery2': 5}
ROASTING_COST_DARK = {'roastery1': 5, 'roastery2': 6}

# Shipping costs from roasteries to cafes
SHIPPING_COST_ROASTERY_TO_CAFE = {
    ('roastery1', 'cafe1'): 5,
    ('roastery1', 'cafe2'): 3,
    ('roastery1', 'cafe3'): 6,
    ('roastery2', 'cafe1'): 4,
    ('roastery2', 'cafe2'): 5,
    ('roastery2', 'cafe3'): 2
}

# Cafe demand
LIGHT_COFFEE_DEMAND = {'cafe1': 20, 'cafe2': 30, 'cafe3': 40}
DARK_COFFEE_DEMAND = {'cafe1': 20, 'cafe2': 20, 'cafe3': 100}

# Entity lists
SUPPLIERS = list(SUPPLIER_CAPACITY.keys())
ROASTERIES = list(ROASTING_COST_LIGHT.keys())
CAFES = list(LIGHT_COFFEE_DEMAND.keys())


def get_supplier_info(supplier_id: str) -> dict:
    """Get supplier information (capacity, shipping costs)"""
    if supplier_id not in SUPPLIER_CAPACITY:
        return {"error": f"Unknown supplier: {supplier_id}"}

    return {
        "supplier_id": supplier_id,
        "capacity": SUPPLIER_CAPACITY[supplier_id],
        "shipping_costs": {
            roastery: cost
            for (s, roastery), cost in SHIPPING_COST_SUPPLIER_TO_ROASTERY.items()
            if s == supplier_id
        }
    }


def get_all_supply_chain_data() -> dict:
    """Get complete supply chain data for optimization"""
    return {
        "suppliers": SUPPLIERS,
        "roasteries": ROASTERIES,
        "cafes": CAFES,
        "supplier_capacity": SUPPLIER_CAPACITY,
        "shipping_supplier_roastery": SHIPPING_COST_SUPPLIER_TO_ROASTERY,
        "roasting_cost_light": ROASTING_COST_LIGHT,
        "roasting_cost_dark": ROASTING_COST_DARK,
        "shipping_roastery_cafe": SHIPPING_COST_ROASTERY_TO_CAFE,
        "light_demand": LIGHT_COFFEE_DEMAND,
        "dark_demand": DARK_COFFEE_DEMAND
    }
