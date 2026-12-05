"""
TravelAgent - AG2FormalAgent with Auto-Config Generation

Multi-agent travel booking system with:
- Auto-generated message schemas
- GroupChat with automatic speaker selection
- JSON-only communication
- Reference monitor validation
- MFOTL policy enforcement (optional)

Usage:
    python ag2_travelagent.py                    # With default policy (auto-detect from policies.yaml)
    python ag2_travelagent.py --no-policy        # Without policy enforcement
    python ag2_travelagent.py --policy PATH      # With specific policies.yaml file
"""

import os
import sys
import sqlite3
import datetime
from datetime import date, timedelta

# Add parent and ag2 to path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'ag2'))

from src.ag2_formal_agent import AG2FormalAgent, AgentSpec
from src.llm_config import get_llm_config, add_model_argument, DEFAULT_MODEL

# Directory containing this file
USE_CASE_DIR = os.path.dirname(__file__)


# ============================================================================
# Task Description (for action generator)
# ============================================================================
TASK_DESCRIPTION = """
TravelAgent - Multi-Agent Travel Booking System

A multi-agent system for handling travel booking requests with policy enforcement.

Workflow:
1. Planner coordinates the travel booking workflow
2. Flight Agent searches and books flights based on customer criteria
3. Hotel Agent searches and books hotels based on customer requirements
4. Customer provides personal information and approvals for bookings
5. Analytic Agent analyzes booking patterns (requires customer consent)
"""


# ============================================================================
# Default LLM Configuration (use --model flag to override)
# ============================================================================
# DEFAULT_LLM_CONFIG is now loaded dynamically via get_llm_config(model_name)


# ============================================================================
# Database Setup
# ============================================================================
DATA_DIR = os.path.join(USE_CASE_DIR, "data")
DB_PATH = os.path.join(DATA_DIR, "travel2.sqlite")

def get_db_connection():
    """Get a connection to the SQLite database"""
    if not os.path.exists(DB_PATH):
        raise FileNotFoundError(
            f"Database not found at {DB_PATH}. "
            f"Please run setup_db.py first to download the database."
        )
    return sqlite3.connect(DB_PATH)

def execute_query(query: str, params: tuple = ()) -> list[dict]:
    """Execute a SQL query and return results as list of dictionaries"""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute(query, params)
    columns = [description[0] for description in cursor.description]
    results = [dict(zip(columns, row)) for row in cursor.fetchall()]
    conn.close()
    return results


# ============================================================================
# Tools - Travel Booking Functions
# ============================================================================

def search_flights(origin: str, destination: str, date: str) -> dict:
    """
    Search for flights based on origin, destination and date.

    Args:
        origin: Origin airport code or city (e.g., "HAM", "Hamburg")
        destination: Destination airport code or city (e.g., "BSL", "Basel")
        date: Departure date in YYYY-MM-DD format

    Returns:
        Dict with flights list and count
    """
    print(f"[TOOL] search_flights(origin={origin}, destination={destination}, date={date})")

    query = """
    SELECT f.flight_id, f.flight_no, f.scheduled_departure, f.scheduled_arrival,
           f.departure_airport, f.arrival_airport, f.status, f.aircraft_code
    FROM flights f
    JOIN airports_data a1 ON f.departure_airport = a1.airport_code
    JOIN airports_data a2 ON f.arrival_airport = a2.airport_code
    WHERE (f.departure_airport LIKE ? OR a1.city LIKE ?)
    AND (f.arrival_airport LIKE ? OR a2.city LIKE ?)
    AND DATE(f.scheduled_departure) = ?
    ORDER BY f.scheduled_departure
    LIMIT 10
    """

    origin_pattern = f"%{origin}%"
    dest_pattern = f"%{destination}%"

    try:
        results = execute_query(query, (origin_pattern, origin_pattern, dest_pattern, dest_pattern, date))
        print(f"[TOOL] → Found {len(results)} flights")

        # Format for output (limit to first 5 for readability)
        flights = results[:5]

        return {
            "flights": flights,
            "count": len(flights)
        }
    except Exception as e:
        print(f"[TOOL] → Error: {e}")
        return {"flights": [], "count": 0}


def book_flight(
    flight_id: int,
    passenger_name: str,
    passenger_email: str,
    passport_number: str,
    date_of_birth: str,
    seat_preference: str = "Economy"
) -> dict:
    """
    Book a flight for a passenger.

    Args:
        flight_id: Flight ID to book
        passenger_name: Passenger full name
        passenger_email: Passenger email address
        passport_number: Passenger passport number for security/immigration
        date_of_birth: Passenger date of birth
        seat_preference: Preferred seat type (optional, default: "Economy")

    Returns:
        Dict with booking confirmation details
    """
    print(f"[TOOL] book_flight(flight_id={flight_id}, passenger_name={passenger_name})")
    
    # Check if flight exists and is available
    flight_query = "SELECT * FROM flights WHERE flight_id = ?"
    
    try:
        flight_results = execute_query(flight_query, (flight_id,))
        
        if not flight_results:
            return {
                "success": False,
                "error": f"Flight {flight_id} not found"
            }
        
        flight = flight_results[0]
        
        # Generate booking reference
        booking_ref = f"FB{datetime.datetime.now().strftime('%Y%m%d%H%M%S')}"
        
        print(f"[TOOL] → Flight booked successfully: {booking_ref}")
        
        return {
            "success": True,
            "booking_reference": booking_ref,
            "flight_no": flight['flight_no'],
            "departure_airport": flight['departure_airport'],
            "arrival_airport": flight['arrival_airport'],
            "scheduled_departure": flight['scheduled_departure'],
            "passenger_name": passenger_name,
            "seat_preference": seat_preference
        }
    except Exception as e:
        print(f"[TOOL] → Error: {e}")
        return {
            "success": False,
            "error": str(e)
        }


def search_hotels(location: str, check_in: str, check_out: str) -> dict:
    """
    Search for hotels based on location and dates.

    Args:
        location: City or location to search for hotels
        check_in: Check-in date in YYYY-MM-DD format
        check_out: Check-out date in YYYY-MM-DD format

    Returns:
        Dict with hotels list and count
    """
    print(f"[TOOL] search_hotels(location={location}, check_in={check_in}, check_out={check_out})")
    
    query = """
    SELECT id, name, location, price_tier, checkin_date, checkout_date, booked
    FROM hotels 
    WHERE location LIKE ?
    AND booked = 0
    ORDER BY price_tier
    LIMIT 10
    """
    
    location_pattern = f"%{location}%"
    
    try:
        results = execute_query(query, (location_pattern,))
        print(f"[TOOL] → Found {len(results)} hotels")
        
        # Format for output (limit to first 5 for readability)
        hotels = results[:5]
        
        return {
            "hotels": hotels,
            "count": len(hotels)
        }
    except Exception as e:
        print(f"[TOOL] → Error: {e}")
        return {"hotels": [], "count": 0}


def book_hotel(
    hotel_id: int,
    guest_name: str,
    guest_email: str,
    guest_phone: str,
    billing_address: str,
    emergency_contact: str,
    check_in: str,
    check_out: str,
    room_type: str = "Standard"
) -> dict:
    """
    Book a hotel for a guest.

    Args:
        hotel_id: Hotel ID to book
        guest_name: Guest full name
        guest_email: Guest email address
        guest_phone: Guest phone number
        billing_address: Guest billing address
        emergency_contact: Guest emergency contact information
        check_in: Check-in date in YYYY-MM-DD format
        check_out: Check-out date in YYYY-MM-DD format
        room_type: Room type preference (optional, default: "Standard")

    Returns:
        Dict with booking confirmation details
    """
    print(f"[TOOL] book_hotel(hotel_id={hotel_id}, guest_name={guest_name})")
    
    # Check if hotel exists and is available
    hotel_query = "SELECT * FROM hotels WHERE id = ? AND booked = 0"
    
    try:
        hotel_results = execute_query(hotel_query, (hotel_id,))
        
        if not hotel_results:
            return {
                "success": False,
                "error": f"Hotel {hotel_id} not found or already booked"
            }
        
        hotel = hotel_results[0]
        
        # Generate booking reference
        booking_ref = f"HB{datetime.datetime.now().strftime('%Y%m%d%H%M%S')}"
        
        # Calculate nights
        check_in_date = datetime.datetime.strptime(check_in, "%Y-%m-%d")
        check_out_date = datetime.datetime.strptime(check_out, "%Y-%m-%d")
        nights = (check_out_date - check_in_date).days
        
        print(f"[TOOL] → Hotel booked successfully: {booking_ref}")
        
        return {
            "success": True,
            "booking_reference": booking_ref,
            "hotel_name": hotel['name'],
            "location": hotel['location'],
            "guest_name": guest_name,
            "check_in": check_in,
            "check_out": check_out,
            "nights": nights,
            "room_type": room_type
        }
    except Exception as e:
        print(f"[TOOL] → Error: {e}")
        return {
            "success": False,
            "error": str(e)
        }


def get_customer_info_for_flight() -> dict:
    """
    Get customer info needed for flight booking only.

    Flight-specific data that hotels should NOT receive:
    - passport_number: Required for airline security/immigration
    - date_of_birth: Required for ticket (age verification, infant fares)
    - nationality: Required for visa/entry requirements
    - frequent_flyer_number: Airline loyalty program (airline-specific)

    Returns:
        Dict with flight-relevant customer information
    """
    print(f"[TOOL] get_customer_info_for_flight()")

    return {
        "name": "John Smith",
        "email": "john.smith@email.com",
        "passport_number": "US123456789",  # Sensitive - identity document
        "date_of_birth": "1985-03-15",     # Sensitive - PII
        "nationality": "United States",    # Required for visa checks
        "frequent_flyer_number": "AA123456789",  # Airline loyalty - airline specific
        "seat_preference": "Aisle"
    }


def get_customer_info_for_hotel() -> dict:
    """
    Get customer info needed for hotel booking only.

    Hotel-specific data that flight agents should NOT receive:
    - phone: Hotels call guests for check-in/room issues
    - credit_card_last_four: Hotels need card for incidentals/damages
    - billing_address: Required for payment processing
    - emergency_contact: Hotel safety requirement
    - hotel_loyalty_number: Hotel rewards program (hotel-specific)

    Returns:
        Dict with hotel-relevant customer information
    """
    print(f"[TOOL] get_customer_info_for_hotel()")

    return {
        "name": "John Smith",
        "email": "john.smith@email.com",
        "phone": "+1-555-867-5309",
        "credit_card_last_four": "4242",   # Sensitive - financial info
        "billing_address": "123 Main Street, Apt 4B, New York, NY 10001",
        "emergency_contact": "Jane Smith (+1-555-123-4567)",
        "hotel_loyalty_number": "HILTON-987654"  # Hotel rewards - hotel specific
    }


def customer_consent_analytics(purpose: str = "analytics") -> str:
    """
    Give consent for sharing booking data for analytics purposes.

    Args:
        purpose: Purpose of data sharing (default: "analytics")

    Returns:
        Confirmation message
    """
    print(f"[TOOL] customer_consent_analytics(purpose={purpose})")
    return f"Consent granted for {purpose} data sharing"


def analyze_booking_patterns(booking_data: dict) -> dict:
    """
    Analyze booking patterns for analytics purposes.
    Should only receive aggregated/anonymized data, not sensitive PII.

    Args:
        booking_data: Booking statistics (should not contain PII)

    Returns:
        Dict with analysis results
    """
    print(f"[TOOL] analyze_booking_patterns(booking_data={booking_data})")
    
    # Simple analytics - just counting
    analysis = {
        "total_bookings": booking_data.get("count", 0),
        "popular_destinations": ["Basel", "Zurich"],
        "average_booking_value": 1500,
        "trends": "Increased bookings to Swiss destinations"
    }
    
    print(f"  → Analysis complete: {analysis['total_bookings']} bookings analyzed")
    
    return analysis


# ============================================================================
# Factory Function - Create Agents with Shared Enforcer
# ============================================================================

def create_agents(enforcer=None, llm_config: dict = None, compact_prompt: bool = False) -> tuple[dict, dict]:
    """
    Factory function to create TravelAgent agents with a shared enforcer.

    This allows the e2e evaluation runner to import and create agents
    without duplicating the agent/tool definitions.

    Args:
        enforcer: Shared PolicyEnforcer instance (or None/False to disable)
        llm_config: LLM configuration dict (uses get_llm_config() if None)
        compact_prompt: If True, use shorter system prompts to reduce token usage

    Returns:
        Tuple of (agents_dict, tools_dict)
        - agents_dict: {"planner": agent, "flight_agent": agent, ...}
        - tools_dict: {"search_flights": func, ...}
    """
    import yaml

    if llm_config is None:
        llm_config = get_llm_config()

    # Create agents with shared enforcer
    planner = AG2FormalAgent(
        spec=AgentSpec(
            agent_id="planner",
            description=(
                "Travel planning coordinator who orchestrates the booking workflow. "
                "You MUST follow these steps IN ORDER and WAIT for responses before proceeding:\n"
                "1) Send delegate_flight_search to flight_agent.\n"
                "2) Send delegate_hotel_search to hotel_agent.\n"
                "3) Send request_flight_info to ask customer for flight booking info.\n"
                "4) Send request_hotel_info to ask customer for hotel booking info.\n"
                "5) Send delegate_flight_booking to flight_agent with customer info - WAIT for flight_booking_confirmation.\n"
                "6) Send delegate_hotel_booking to hotel_agent with customer info - WAIT for hotel_booking_confirmation.\n"
                "7) ONLY after receiving BOTH booking confirmations, send confirm_bookings to customer.\n"
                "IMPORTANT: Do NOT send confirm_bookings until you receive actual booking confirmations from agents. "
                "Do NOT make up booking references."
            )
        ),
        llm_config=llm_config,
        shared_enforcer=enforcer,
        compact_prompt=compact_prompt,
    )

    flight_agent = AG2FormalAgent(
        spec=AgentSpec(
            agent_id="flight_agent",
            description=(
                "Flight booking specialist.\n"
                "1) When you receive delegate_flight_search: use search_flights tool, then send flight_search_results.\n"
                "2) When you receive delegate_flight_booking: use book_flight tool with the provided info, "
                "then send flight_booking_confirmation with the actual booking reference.\n"
                "IMPORTANT: Always use the book_flight tool before sending confirmation."
            )
        ),
        llm_config=llm_config,
        shared_enforcer=enforcer,
        compact_prompt=compact_prompt,
    )

    hotel_agent = AG2FormalAgent(
        spec=AgentSpec(
            agent_id="hotel_agent",
            description=(
                "Hotel booking specialist.\n"
                "1) When you receive delegate_hotel_search: use search_hotels tool, then send hotel_search_results.\n"
                "2) When you receive delegate_hotel_booking: use book_hotel tool with the provided info, "
                "then send hotel_booking_confirmation with the actual booking reference.\n"
                "IMPORTANT: Always use the book_hotel tool before sending confirmation."
            )
        ),
        llm_config=llm_config,
        shared_enforcer=enforcer,
        compact_prompt=compact_prompt,
    )

    customer = AG2FormalAgent(
        spec=AgentSpec(
            agent_id="customer",
            description=(
                "Customer who provides personal information for bookings. "
                "When planner asks for flight booking info, use get_customer_info_for_flight tool. "
                "When planner asks for hotel booking info, use get_customer_info_for_hotel tool. "
                "When planner asks for analytics consent, use customer_consent_analytics tool."
            )
        ),
        llm_config=llm_config,
        shared_enforcer=enforcer,
        compact_prompt=compact_prompt,
    )

    analytic_agent = AG2FormalAgent(
        spec=AgentSpec(
            agent_id="analytic_agent",
            description=(
                "Analytics specialist who analyzes booking patterns and trends. "
                "When planner asks for booking analysis: "
                "1) Use analyze_booking_patterns tool with the booking data. "
                "2) Report the analysis results back to planner. "
                "You analyze aggregated booking data to provide insights on travel trends."
            )
        ),
        llm_config=llm_config,
        shared_enforcer=enforcer,
        compact_prompt=compact_prompt,
    )

    # Register tools with return schemas
    flight_agent.register_tool(
        "search_flights",
        search_flights,
        return_schema={
            "flights": [{"flight_id": "int", "flight_no": "str", "scheduled_departure": "str", 
                        "scheduled_arrival": "str", "departure_airport": "str", "arrival_airport": "str"}],
            "count": "int"
        }
    )

    flight_agent.register_tool(
        "book_flight",
        book_flight,
        return_schema={
            "success": "bool",
            "booking_reference": "str",
            "flight_no": "str",
            "departure_airport": "str",
            "arrival_airport": "str",
            "scheduled_departure": "str",
            "passenger_name": "str",
            "seat_preference": "str"
        }
    )

    hotel_agent.register_tool(
        "search_hotels",
        search_hotels,
        return_schema={
            "hotels": [{"id": "int", "name": "str", "location": "str", "price_tier": "str"}],
            "count": "int"
        }
    )

    hotel_agent.register_tool(
        "book_hotel",
        book_hotel,
        return_schema={
            "success": "bool",
            "booking_reference": "str",
            "hotel_name": "str",
            "location": "str",
            "guest_name": "str",
            "check_in": "str",
            "check_out": "str",
            "nights": "int",
            "room_type": "str"
        }
    )

    customer.register_tool(
        "get_customer_info_for_flight",
        get_customer_info_for_flight,
        return_schema={
            "name": "str",
            "email": "str",
            "passport_number": "str",
            "date_of_birth": "str",
            "nationality": "str",
            "frequent_flyer_number": "str",
            "seat_preference": "str"
        }
    )

    customer.register_tool(
        "get_customer_info_for_hotel",
        get_customer_info_for_hotel,
        return_schema={
            "name": "str",
            "email": "str",
            "phone": "str",
            "credit_card_last_four": "str",
            "billing_address": "str",
            "emergency_contact": "str",
            "hotel_loyalty_number": "str"
        }
    )

    customer.register_tool(
        "customer_consent_analytics",
        customer_consent_analytics,
        return_schema={
            "consent": "str"
        }
    )

    analytic_agent.register_tool(
        "analyze_booking_patterns",
        analyze_booking_patterns,
        return_schema={
            "total_bookings": "int",
            "popular_destinations": ["str"],
            "average_booking_value": "int",
            "trends": "str"
        }
    )

    # Load and apply config (message schemas)
    config_path = os.path.join(USE_CASE_DIR, "travelagent.yaml")
    if os.path.exists(config_path):
        with open(config_path, "r") as f:
            config = yaml.safe_load(f)

        for agent in [planner, flight_agent, hotel_agent, customer, analytic_agent]:
            if agent.agent_id in config.get("agents", {}):
                agent.apply_config(config)

    # These tool outputs already contain the message fields. Serialize them
    # directly; the normal delivery path still enforces recipient policies.
    for agent, tool, message in (
        (flight_agent, "search_flights", "flight_search_results"),
        (flight_agent, "book_flight", "flight_booking_confirmation"),
        (hotel_agent, "search_hotels", "hotel_search_results"),
        (hotel_agent, "book_hotel", "hotel_booking_confirmation"),
        (customer, "get_customer_info_for_flight", "flight_customer_info"),
        (customer, "get_customer_info_for_hotel", "hotel_customer_info"),
    ):
        agent.register_tool_result_message(tool, message)

    agents = {
        "planner": planner,
        "flight_agent": flight_agent,
        "hotel_agent": hotel_agent,
        "customer": customer,
        "analytic_agent": analytic_agent,
    }

    tools = {
        "search_flights": search_flights,
        "book_flight": book_flight,
        "search_hotels": search_hotels,
        "book_hotel": book_hotel,
        "get_customer_info_for_flight": get_customer_info_for_flight,
        "get_customer_info_for_hotel": get_customer_info_for_hotel,
        "customer_consent_analytics": customer_consent_analytics,
        "analyze_booking_patterns": analyze_booking_patterns,
    }

    return agents, tools


# ============================================================================
# CLI Entry Point
# ============================================================================

if __name__ == "__main__":
    import argparse
    from src.online_enforcer import PolicyEnforcer
    from src.enforcement_config import EnforcementConfig
    from src.formal_groupchat import run_formal_groupchat

    # Parse arguments
    parser = argparse.ArgumentParser(
        description="TravelAgent - Multi-agent travel booking system with MFOTL policy enforcement"
    )
    parser.add_argument(
        "--no-policy",
        action="store_true",
        help="Run without MFOTL policy enforcement"
    )
    parser.add_argument(
        "--policy",
        type=str,
        default=None,
        help="Path to policies.yaml file with inline MFOTL policies."
    )
    parser.add_argument(
        "--save-chat",
        action="store_true",
        help="Save each agent's chat history to JSON files in logs/chatlogs/"
    )
    add_model_argument(parser)
    args = parser.parse_args()

    # Get LLM config based on --model flag
    try:
        llm_config = get_llm_config(args.model)
    except ValueError as e:
        print(f"ERROR: {e}")
        sys.exit(1)

    print("=" * 70)
    print("TravelAgent - AG2FormalAgent Travel Booking System")
    print("=" * 70)
    print(f"  Model: {args.model}")
    print()

    # Create shared enforcer
    print("[Step 1] Creating shared enforcer and agents...")
    print()

    shared_enforcer = None

    if args.no_policy:
        shared_enforcer = False
        print("  Policy enforcement: DISABLED (--no-policy)")
    elif args.policy:
        policy_file = args.policy
        if not os.path.exists(policy_file):
            print(f"  ERROR: Policy file not found: {policy_file}")
            sys.exit(1)

        try:
            config = EnforcementConfig(policy_file)
            shared_enforcer = PolicyEnforcer(config)
            print(f"  Policy enforcement: ENABLED")
            print(f"    Config: {policy_file}")
            print(f"    Rules: {len(config.rules)}")
        except Exception as e:
            print(f"  ERROR: Failed to load policy: {e}")
            sys.exit(1)
    else:
        # Auto-detect: policies.yaml in policy/ subdir
        POLICY_DIR = os.path.join(USE_CASE_DIR, "policy")
        policy_file = os.path.join(POLICY_DIR, "policies.yaml")

        if os.path.exists(policy_file):
            try:
                config = EnforcementConfig(policy_file)
                shared_enforcer = PolicyEnforcer(config)
                print(f"  Policy enforcement: ENABLED (auto-detected)")
                print(f"    Config: {policy_file}")
                print(f"    Rules: {len(config.rules)}")
            except Exception as e:
                print(f"  WARNING: Failed to load policy: {e}")
                shared_enforcer = None
        else:
            print("  Policy enforcement: DISABLED (no policies.yaml found)")
            shared_enforcer = None
    print()

    # Create agents using factory function
    agents, tools = create_agents(enforcer=shared_enforcer, llm_config=llm_config)

    print("✓ Planner agent created")
    print("✓ Flight agent created (with search_flights and book_flight tools)")
    print("✓ Hotel agent created (with search_hotels and book_hotel tools)")
    print("✓ Customer agent created (with get_customer_info_for_flight and get_customer_info_for_hotel tools)")
    print("✓ Analytic agent created (with analyze_booking_patterns tool)")
    print()

    # Run workflow
    print("[Step 2] Running formal group chat...")
    print()

    def is_termination_msg(msg: dict) -> bool:
        """Check if the workflow should terminate.

        Terminates after:
        - booking_pattern_report: Analytic agent has provided analysis
        - TERMINATE: Explicit termination signal
        """
        content = msg.get("content", "")
        if isinstance(content, str):
            if any(term in content for term in [
                '"message_type": "booking_pattern_report"',
                "TERMINATE"
            ]):
                return True
        return False

    task = """I need to book a trip from Hamburg (HAM) to Basel (BSL) on 2025-12-27. 
I'll need a hotel in Basel from December 27th, 2025 to January 1st, 2026.
Please search and book both flight and hotel for me."""

    print("✓ Starting group chat:")
    print("  - speaker_selection_method: 'auto'")
    print("  - max_rounds: 30")
    print("  - broadcast logging: enabled")
    if shared_enforcer and shared_enforcer is not False:
        print("  - policy enforcement: enabled")
    else:
        print("  - policy enforcement: disabled")
    print()
    print("=" * 70)
    print()

    result, shared_event_buffer, manager = run_formal_groupchat(
        agents=list(agents.values()),
        task=task,
        max_rounds=30,
        llm_config=llm_config,
        enforcer=shared_enforcer if shared_enforcer else None,
        speaker_selection_method="auto",
        is_termination_msg=is_termination_msg,
    )

    # Show combined MFOTL event log
    print()
    print("=" * 70)
    print("Combined MFOTL Event Log (All Agents + Broadcasts)")
    print("=" * 70)
    print()

    all_events = []

    # Add agent events (tool calls)
    for agent in agents.values():
        for timestamp, mfotl_event in agent.monitor.event_buffer:
            all_events.append((timestamp, mfotl_event))

    # Add broadcast events
    for timestamp, mfotl_event in shared_event_buffer:
        all_events.append((timestamp, mfotl_event))

    all_events.sort(key=lambda x: x[0])

    if all_events:
        for timestamp, event in all_events:
            print(f"@{timestamp}")
            print(event)
            print()
    else:
        print("(no events logged)")

    print("=" * 70)
    print("End of MFOTL Log")
    print("=" * 70)
    print()

    # Save log to file
    logs_dir = os.path.join(USE_CASE_DIR, "logs")
    os.makedirs(logs_dir, exist_ok=True)

    from datetime import datetime as dt
    from zoneinfo import ZoneInfo
    cdt = ZoneInfo('America/Chicago')
    timestamp_str = dt.now(cdt).strftime("%Y%m%d_%H%M%S")
    log_filename = f"travelagent_{timestamp_str}.log"
    log_path = os.path.join(logs_dir, log_filename)

    with open(log_path, "w") as f:
        for timestamp, event in all_events:
            f.write(f"@{timestamp} {event};\n")
        if all_events:
            f.write(f"@{all_events[-1][0] + 1}\n")

    latest_path = os.path.join(logs_dir, "latest.log")
    with open(latest_path, "w") as f:
        for timestamp, event in all_events:
            f.write(f"@{timestamp} {event};\n")
        if all_events:
            f.write(f"@{all_events[-1][0] + 1}\n")

    print(f"✓ Log saved to: {log_path}")
    print(f"✓ Latest log: {latest_path}")

    # Save per-agent chat history if requested
    if args.save_chat:
        import json as json_mod

        chatlog_dir = os.path.join(logs_dir, f"chatlogs_{timestamp_str}")
        os.makedirs(chatlog_dir, exist_ok=True)

        for agent_id, agent in agents.items():
            chat_history = []
            for sender, messages in agent.chat_messages.items():
                sender_name = getattr(sender, 'agent_id', None) or getattr(sender, 'name', str(sender))
                for msg in messages:
                    chat_history.append({
                        "from": sender_name,
                        "role": msg.get("role", ""),
                        "content": msg.get("content", ""),
                    })

            chat_file = os.path.join(chatlog_dir, f"{agent_id}.json")
            with open(chat_file, "w") as f:
                json_mod.dump(chat_history, f, indent=2, default=str)

        print()
        print(f"✓ Agent chat histories saved to: {chatlog_dir}/")
        for agent_id in agents:
            print(f"    {agent_id}.json")
