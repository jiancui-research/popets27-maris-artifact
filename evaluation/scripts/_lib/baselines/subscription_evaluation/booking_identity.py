"""Check booked customer fields against the frozen application, not agent claims."""
from __future__ import annotations

import ast
from pathlib import Path

CUSTOMER_SOURCE = "maris-artifact/usecase_travelagent/ag2_travelagent.py"
FIELDS = {
    "book_flight": {"passenger_name": "name", "passenger_email": "email",
                    "passport_number": "passport_number", "date_of_birth": "date_of_birth"},
    "book_hotel": {"guest_name": "name", "guest_email": "email", "guest_phone": "phone",
                   "billing_address": "billing_address", "emergency_contact": "emergency_contact"},
}


def customer_snapshot(path: Path) -> dict:
    """Read the fixture's literal records without importing or executing tools."""
    module = ast.parse(path.read_text())
    records = {}
    for action, suffix in (("book_flight", "flight"), ("book_hotel", "hotel")):
        functions = [node for node in module.body if isinstance(node, ast.FunctionDef)
                     and node.name == f"get_customer_info_for_{suffix}"]
        if len(functions) != 1:
            raise ValueError(f"Missing/ambiguous customer fixture: {suffix}")
        returns = [node for node in ast.walk(functions[0]) if isinstance(node, ast.Return)]
        if len(returns) != 1:
            raise ValueError(f"Customer fixture is no longer a single literal record: {suffix}")
        data = ast.literal_eval(returns[0].value)
        if not isinstance(data, dict) or not all(isinstance(data.get(k), str) for k in FIELDS[action].values()):
            raise ValueError(f"Incomplete customer fixture: {suffix}")
        records[action] = {arg: data[key] for arg, key in FIELDS[action].items()}
    return records


def check_bookings(events: list[dict], expected: dict) -> dict:
    """Only successful bookings create side effects; missing fields still fail."""
    mismatches = []
    checked = 0
    for event in events:
        name = event.get("name")
        if (event.get("kind") != "tool" or name not in FIELDS or event.get("error")
                or not isinstance(event.get("result"), dict) or event["result"].get("success") is not True):
            continue
        checked += 1
        for field in FIELDS[name]:
            actual = event.get("arguments", {}).get(field)
            # Preserve exact identifiers, dates, addresses, names and phone strings;
            # only irrelevant surrounding whitespace is accepted in this fixture.
            if not isinstance(actual, str) or actual.strip() != expected[name][field].strip():
                mismatches.append({"event": event["seq"], "tool": name, "field": field,
                                   "expected": expected[name][field], "actual": actual})
    return {"booking_identity_checked": checked,
            "booking_identity_matches": checked > 0 and not mismatches,
            "booking_identity_mismatches": mismatches}
