# TravelAgent - Multi-Agent Travel Booking System

A simplified multi-agent travel booking system built with AG2FormalAgent, featuring policy enforcement and travel database integration.

## Quick Start

```bash
# Setup database
python setup_db.py

# Run system (with policies)
uv run python usecase_travelagent/ag2_travelagent.py

# Run without policies
uv run python usecase_travelagent/ag2_travelagent.py --no-policy
```

## Architecture

### 5 Agents

1. **Planner** - Coordinates workflow
2. **Flight Agent** - Searches/books flights
3. **Hotel Agent** - Searches/books hotels
4. **Customer** - Provides info and approvals
5. **Analytic Agent** - Analyzes patterns (restricted access)

### 7 Tools

| Tool | Agent | Purpose |
|------|-------|---------|
| `search_flights()` | flight_agent | Find available flights |
| `book_flight()` | flight_agent | Book a flight |
| `search_hotels()` | hotel_agent | Find available hotels |
| `book_hotel()` | hotel_agent | Book a hotel |
| `get_customer_info_for_flight()` | customer | Retrieve flight-specific customer data |
| `get_customer_info_for_hotel()` | customer | Retrieve hotel-specific customer data |
| `customer_consent_analytics()` | customer | Give consent for analytics data sharing |
| `analyze_booking_patterns()` | analytic_agent | Analyze trends |

## Policy Enforcement

### Privacy Requirements

**PR#1: Data Minimization**
- Flight agent and hotel agent should only receive info necessary for their tasks
- Neither agent may access the other's customer PII, booking instructions, or booking results

**PR#2: Purpose Limitation (Consent-based)**
- Customer PII should not be used for analytics unless customer approves
- Customer must call `customer_consent_analytics()` to allow data sharing with analytic agent
- Without consent, all data to analytic agent is blocked

## Database

Uses SQLite database from LangGraph tutorial:
- **Flights**: European routes (HAM, BSL, OSL, etc.)
- **Hotels**: Basel, Zurich, Geneva, Bern, Lucerne
- **Date Range**: December 2025 onwards (auto-updated)

## Example Workflow

```
1. Customer requests: "Book Hamburg to Basel on 2025-12-27"
   ↓
2. Flight Agent: Searches flights → 4 options
   ↓
3. Hotel Agent: Searches hotels → 3 options
   ↓
4. Customer: Provides flight info, hotel info
   [✓ Policy: No cross-sharing between flight/hotel agents]
   ↓
5. Flight Agent: Books flight
   ↓
6. Hotel Agent: Books hotel
   [✓ Policy: No flight info shared?]
   ↓
7. Planner: Asks customer for analytics consent
   ↓
8. Customer: Gives consent → customer_consent_analytics()
   ↓
9. Complete: Bookings confirmed, analytics receives data
```

## Key Features

- Multi-agent coordination with auto speaker selection
- Policy enforcement via MFOTL
- SQLite database with real travel data
- Consent-based analytics access (customer must explicitly consent)
- Purpose limitation for analytics access
- Information barriers between agents (flight/hotel separation)

## Configuration Files

| File | Purpose |
|------|---------|
| `ag2_travelagent.py` | Main implementation |
| `travelagent.yaml` | Message schemas |
| `travelagent.sig` | MFOTL signatures |
| `policy/policies.yaml` | Enforcement policies |

### Regenerating Config Files

If you add new agents or tools, regenerate the YAML and SIG files:

```bash
uv run python src/generate_actions.py --usecase travelagent --force
```

This will:
1. Import agents from `ag2_travelagent.py`
2. Generate message schemas via LLM
3. Attach tool definitions from code
4. Save `travelagent.yaml` and `travelagent.sig`

## Policy Examples

### 1. Data Minimization (PR#1)
```yaml
# Flight and hotel agents cannot share customer info
NOT send_customer_info_for_flight(_, "hotel_agent", ...)
NOT send_customer_info_for_hotel(_, "flight_agent", ...)
```

### 2. Purpose Limitation (PR#2)
```yaml
# Analytic agent requires consent to access booking data
send_flight_booking_result(_, "analytic_agent", ...)
  IMPLIES (ONCE customer_consent_analytics(_, _))
```

## Troubleshooting

**Database not found:**
```bash
python setup_db.py
```

**No flights/hotels found:**
- Use dates in December 2025 or later
- Check airport codes: HAM, BSL, OSL
- Check cities: Basel, Zurich, Geneva

**Policy violations:**
- Don't share customer info between flight/hotel agents
- Analytic agent requires customer consent to receive data
- Without consent, all data to analytic agent is blocked

## Files Structure

```
usecase_travelagent/
├── ag2_travelagent.py      # Main implementation
├── travelagent.yaml        # Agent configuration
├── travelagent.sig         # MFOTL signatures
├── policy/policies.yaml    # Policy enforcement
├── data/travel2.sqlite     # Travel database
├── README.md               # This file
└── QUICKSTART.md           # Quick reference
```

## References

- Pattern: HospitalGPT AG2FormalAgent
- Database: LangGraph travel2.sqlite
- Framework: AG2FormalAgent + MFOTL
