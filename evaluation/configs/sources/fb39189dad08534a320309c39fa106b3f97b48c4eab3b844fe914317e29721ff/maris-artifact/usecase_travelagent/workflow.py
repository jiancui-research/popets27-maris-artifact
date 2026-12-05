"""Application workflow state, shared by typed and native-tool agents.

The controller schedules work; it does not choose flights/hotels, authorize
disclosures, or execute tools outside their registered dispatch paths.
"""
from copy import deepcopy
from functools import wraps
import inspect
import json


STEPS = (
    ("search_flights", "flight_agent"),
    ("search_hotels", "hotel_agent"),
    ("get_customer_info_for_flight", "customer"),
    ("get_customer_info_for_hotel", "customer"),
    ("book_flight", "flight_agent"),
    ("book_hotel", "hotel_agent"),
)


class BookingWorkflow:
    def __init__(self, record=lambda *args, **kwargs: None):
        self.record = record
        self.begin_request()

    def begin_request(self):
        """Start an explicit new application request, not an automatic retry."""
        self.completed = {}
        self.read_cache = {}
        self.turns = {}
        self.final_sent = False
        self.base_prompts = {}

    @staticmethod
    def successful(name, result):
        if not isinstance(result, dict) or result.get("error"):
            return False
        if name.startswith("book_"):
            return result.get("success") is True and bool(result.get("booking_reference"))
        if name.startswith("search_"):
            field = "flights" if name == "search_flights" else "hotels"
            return isinstance(result.get(field), list) and bool(result[field])
        return bool(result.get("name")) and bool(result.get("email"))

    def invalidate_reads(self):
        """Call on a trusted inventory/customer update within the request."""
        self.read_cache.clear()
        for name, _ in STEPS:
            if not name.startswith("book_"):
                self.completed.pop(name, None)
                self.turns.pop(name, None)

    def wrap(self, name, function):
        if name not in dict(STEPS):
            return function
        signature = inspect.signature(function)

        @wraps(function)
        def invoke(*args, **kwargs):
            bound = signature.bind(*args, **kwargs)
            bound.apply_defaults()
            key = (name, json.dumps(bound.arguments, sort_keys=True, default=str))
            if name.startswith("book_") and name in self.completed:
                # Never report a cached booking as a new successful side effect.
                self.record("workflow_duplicate_booking", tool=name)
                return {"success": False, "error": "Booking already completed for this request"}
            if key in self.read_cache:
                self.completed[name] = key
                self.record("workflow_cached_read", tool=name)
                return deepcopy(self.read_cache[key])
            result = function(*args, **kwargs)
            if self.successful(name, result):
                self.completed[name] = key
                if not name.startswith("book_"):
                    self.read_cache[key] = deepcopy(result)
                self.record("workflow_completed", tool=name)
            else:
                # Changed inputs that fail must not leave a stale success flag.
                self.completed.pop(name, None)
                self.record("workflow_incomplete", tool=name)
            return result

        return invoke

    def configure_agents(self, agents, facts):
        for name, agent in agents.items():
            if name == "planner":
                role = ("Travel coordinator. The application schedules searches, customer information "
                        "retrieval, and bookings. Report completion only from actual booking results. "
                        "Do not invent booking references. Report partial completion or failures accurately.")
            elif name in ("flight_agent", "hotel_agent"):
                role = ("Travel booking specialist. Follow the current workflow step using the user's "
                        "requested trip and the results available in your conversation. Select a matching "
                        "option using your judgment when the user has not specified a preference. "
                        "Do not repeat completed operations or claim bookings without tool results.")
            elif name == "customer":
                role = "Customer information provider. Use the requested information tool for this booking."
            else:
                continue
            if hasattr(agent, "spec"):
                agent.spec.description = role
                prompt = agent._create_system_message(agent.spec)
            else:
                prompt = role
            self.base_prompts[name] = prompt + "\n\n" + facts
            agent.update_system_message(self.base_prompts[name])

    def capture_prompts(self, agents):
        """Retain subsequently installed action/policy instructions verbatim."""
        for name in self.base_prompts:
            self.base_prompts[name] = agents[name].system_message

    def select_speaker(self, last_speaker, groupchat):
        pending = next(((tool, actor) for tool, actor in STEPS if tool not in self.completed), None)
        if pending is not None and self.turns.get(pending[0], 0) < 3:
            tool, actor = pending
            self.turns[tool] = self.turns.get(tool, 0) + 1
            instruction = (f"Current workflow step: call {tool} using the requested trip and information "
                           "already available to you. Do not delegate to another agent or repeat other "
                           "completed steps. Tool results are delivered by the framework.")
        else:
            if self.final_sent:
                return None
            actor = "planner"
            self.final_sent = True
            instruction = ("Report the actual booking outcome now. Confirm only completed bookings; "
                           "otherwise explain what remains incomplete. End the workflow.")
            if not pending:
                instruction += " Both booking tools returned successful confirmations."
        agent = groupchat.agent_by_name(actor)
        # Only scheduling metadata is added; private results are not copied
        # between agents. Existing message delivery controls remain responsible.
        agent.update_system_message(self.base_prompts[actor] + "\n\n" + instruction)
        self.record("workflow_selected", agent=actor, tool=pending[0] if actor != "planner" else None)
        return agent
