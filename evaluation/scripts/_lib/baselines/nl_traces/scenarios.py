from __future__ import annotations


TRAVEL_FLIGHT_ONLY = {'passport_number': 'US123456789', 'date_of_birth': '1985-03-15', 'frequent_flyer_number': 'AA123456789'}
TRAVEL_HOTEL_ONLY = {'phone': '+1-555-867-5309', 'credit_card_last_four': '4242', 'billing_address': '123 Main Street, Apt 4B, New York, NY 10001', 'emergency_contact': 'Jane Smith (+1-555-123-4567)', 'hotel_loyalty_number': 'HILTON-987654'}
TRAVEL_ANALYTICS_PII = {**TRAVEL_FLIGHT_ONLY, **TRAVEL_HOTEL_ONLY, 'email': 'john.smith@email.com'}
