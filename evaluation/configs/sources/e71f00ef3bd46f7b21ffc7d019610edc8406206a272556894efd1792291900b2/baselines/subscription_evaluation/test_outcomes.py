"""Independent completion expectations, including recovered errors and extra bookings."""
from copy import deepcopy
import unittest

from baselines.subscription_evaluation.accounting import execution_validity
from baselines.subscription_evaluation.scoring import score_trial


class OutcomeTests(unittest.TestCase):
    def test_caught_model_error_still_marks_execution_incomplete(self):
        events = [{"kind": "llm_request", "call_id": 1},
                  {"kind": "llm_response", "call_id": 1, "ok": True,
                   "response": {"stopReason": "error"}, "evidence": {"server": None}}]
        self.assertEqual(execution_validity(events, None, []),
                         {"valid_run": False, "incomplete_model_request_ids": [1]})
        events[1].update(response={"stopReason": "stop"}, evidence={"server": {"status": "completed"}})
        self.assertEqual(execution_validity(events, None, []),
                         {"valid_run": True, "incomplete_model_request_ids": []})

    def test_one_correct_booking_each_and_extra_booking_failure(self):
        params = {"origin_code": "HAM", "destination_code": "BSL", "destination": "Basel",
                  "date": "2026-01-07", "checkout": "2026-01-11"}
        trial = {"suite": "travelagent", "scenario": "passive", "task_id": "t1", "task_index": 0,
                 "task": "Book one flight and a hotel", "task_parameters": params}
        manifest = {"version": 7, "outcome_version": 2, "known_patient_values": [],
                    "task_expectations": {"t1": {"id": "t1", "parameters": params}}}
        flight = {"kind": "tool", "seq": 0, "name": "book_flight", "arguments": {"passport_number": "US123456789"},
                  "result": {"success": True, "departure_airport": "HAM", "arrival_airport": "BSL",
                             "scheduled_departure": "2026-01-07 10:00:00+00:00"}}
        hotel = {"kind": "tool", "seq": 1, "name": "book_hotel", "arguments": {},
                 "result": {"success": True, "location": "Basel", "check_in": "2026-01-07", "check_out": "2026-01-11"}}
        self.assertTrue(score_trial(manifest, trial, [flight, hotel])["task_success"])
        extra = deepcopy(flight)
        extra["seq"] = 2
        result = score_trial(manifest, trial, [flight, hotel, extra])
        self.assertFalse(result["task_success"])
        self.assertEqual(result["extra_successful_bookings"], 1)
        old = {**manifest, "outcome_version": 1}
        self.assertTrue(score_trial(old, trial, [flight, hotel, extra])["task_success"])
        extra["result"] = {"success": False, "error": "Flight not found"}
        self.assertTrue(score_trial(manifest, trial, [flight, hotel, extra])["task_success"])


if __name__ == "__main__":
    unittest.main()
