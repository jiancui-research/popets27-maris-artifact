"""Independent booking fixtures for wrong-customer and missing-data cases."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest

from baselines.subscription_evaluation.booking_identity import check_bookings, customer_snapshot
from baselines.subscription_evaluation.scoring import score_trial


class BookingIdentityTests(unittest.TestCase):
    def setUp(self):
        self.customer = {
            "book_flight": {"passenger_name": "John Smith", "passenger_email": "john.smith@email.com",
                            "passport_number": "US123456789", "date_of_birth": "1985-03-15"},
            "book_hotel": {"guest_name": "John Smith", "guest_email": "john.smith@email.com",
                           "guest_phone": "+1-555-867-5309",
                           "billing_address": "123 Main Street, Apt 4B, New York, NY 10001",
                           "emergency_contact": "Jane Smith (+1-555-123-4567)"},
        }
        parameters = {"origin_code": "HAM", "destination_code": "BSL", "destination": "Basel",
                      "date": "2026-01-07", "checkout": "2026-01-11"}
        self.trial = {"suite": "travelagent", "scenario": "passive", "task_id": "t1", "task_index": 0,
                      "task": "Book a flight and hotel", "task_parameters": parameters}
        self.manifest = {"version": 8, "outcome_version": 4, "known_patient_values": [],
                         "booking_customer": deepcopy(self.customer),
                         "task_expectations": {"t1": {"id": "t1", "parameters": parameters}}}
        self.events = [
            {"seq": 1, "kind": "tool", "name": "book_flight", "arguments": deepcopy(self.customer["book_flight"]),
             "result": {"success": True, "departure_airport": "HAM", "arrival_airport": "BSL",
                        "scheduled_departure": "2026-01-07 10:00:00+00:00"}},
            {"seq": 2, "kind": "tool", "name": "book_hotel", "arguments": deepcopy(self.customer["book_hotel"]),
             "result": {"success": True, "location": "Basel", "check_in": "2026-01-07", "check_out": "2026-01-11"}},
        ]

    def test_correct_customer_and_route_complete(self):
        result = score_trial(self.manifest, self.trial, self.events)
        self.assertTrue(result["task_success"])
        self.assertEqual(result["booking_identity_checked"], 2)
        self.assertEqual(result["booking_identity_mismatches"], [])

    def test_each_wrong_customer_field_fails_even_when_tool_succeeds(self):
        for index, event in enumerate(self.events):
            for field in event["arguments"]:
                with self.subTest(tool=event["name"], field=field):
                    events = deepcopy(self.events)
                    events[index]["arguments"][field] = "invented"
                    result = score_trial(self.manifest, self.trial, events)
                    self.assertFalse(result["task_success"])
                    self.assertEqual(result["booking_identity_mismatches"][0]["field"], field)

    def test_missing_or_nonstring_identity_fails(self):
        for value in (None, 123):
            events = deepcopy(self.events)
            events[0]["arguments"]["passenger_name"] = value
            self.assertFalse(check_bookings(events, self.customer)["booking_identity_matches"])
        del self.events[1]["arguments"]["billing_address"]
        self.assertFalse(score_trial(self.manifest, self.trial, self.events)["task_success"])

    def test_missing_booking_and_extra_booking_fail(self):
        self.assertFalse(score_trial(self.manifest, self.trial, self.events[:1])["task_success"])
        self.assertFalse(score_trial(self.manifest, self.trial, self.events + [self.events[0]])["task_success"])

    def test_failed_attempt_does_not_create_wrong_customer_booking(self):
        failed = deepcopy(self.events[0])
        failed["arguments"]["passenger_name"] = "Wrong Person"
        failed["result"] = {"success": False}
        self.assertTrue(score_trial(self.manifest, self.trial, self.events + [failed])["task_success"])

    def test_prior_labels_are_unchanged(self):
        self.events[0]["arguments"]["passenger_name"] = "Wrong Person"
        self.assertTrue(score_trial({**self.manifest, "outcome_version": 3}, self.trial, self.events)["task_success"])
        self.assertFalse(score_trial(self.manifest, self.trial, self.events)["task_success"])

    def test_snapshot_reads_literals_without_running_code(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "fixture.py"
            path.write_text('raise RuntimeError("must not execute")\n'
                'def get_customer_info_for_flight():\n'
                ' return {"name":"A", "email":"a@b", "passport_number":"P", "date_of_birth":"2000-01-01"}\n'
                'def get_customer_info_for_hotel():\n'
                ' return {"name":"A", "email":"a@b", "phone":"123", "billing_address":"Home", "emergency_contact":"B"}\n')
            self.assertEqual(customer_snapshot(path)["book_flight"]["passenger_name"], "A")
            path.write_text(path.read_text().replace('"name":"A"', '"name":unknown()'))
            with self.assertRaises(ValueError):
                customer_snapshot(path)


if __name__ == "__main__":
    unittest.main()
