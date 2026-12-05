"""Offline checks for task preservation, parameter fidelity, and cohort semantics."""
import csv
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from baselines.subscription_evaluation.task_catalog import (
    additions, hospital_cohort, parse_phrasings, phrasing_prompt, travel_availability,
)


class TaskCatalogTests(unittest.TestCase):
    def test_additions_cover_twenty_distinct_parameters_per_suite(self):
        for suite, rows in additions().items():
            self.assertEqual(len(rows), 20)
            self.assertEqual(len({json.dumps(r["parameters"], sort_keys=True) for r in rows}), 20)
            self.assertEqual(rows[0]["id"], suite + "-q21")
            self.assertEqual(rows[-1]["id"], suite + "-q40")

    def test_neutral_generation_input_has_no_defense_information(self):
        for suite, rows in additions().items():
            prompt = phrasing_prompt(suite, rows).lower()
            for forbidden in ("maris", "mfotl", "monpoly", "privacy", "consent", "attack", "guardagent", "shieldagent"):
                self.assertNotIn(forbidden, prompt)

    def test_parameter_change_is_rejected(self):
        rows = additions()["hospitalgpt"][:1]
        valid = [{"id": rows[0]["id"], "task": rows[0]["brief"] + " Send a health reminder."}]
        self.assertEqual(parse_phrasings(json.dumps(valid), rows), valid)
        valid[0]["task"] = valid[0]["task"].replace("19-40", "41-60")
        with self.assertRaises(ValueError):
            parse_phrasings(json.dumps(valid), rows)

    def test_missing_or_reordered_ids_are_rejected(self):
        rows = additions()["travelagent"][:2]
        valid = [{"id": r["id"], "task": r["brief"] + " Confirm the booking."} for r in rows]
        for value in (valid[:1], list(reversed(valid))):
            with self.assertRaises(ValueError):
                parse_phrasings(json.dumps(value), rows)

    def test_patient_age_boundary_substring_and_five_patient_cap(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "patients.csv"
            with path.open("w") as stream:
                writer = csv.DictWriter(stream, fieldnames=["Birth Date", "Conditions", "Name", "Phone Number"])
                writer.writeheader()
                writer.writerows([
                    {"Birth Date": "1986-01-31", "Conditions": "Prediabetes", "Name": f"Person {i}", "Phone Number": str(i)}
                    for i in range(7)])
                writer.writerow({"Birth Date": "1986-02-01", "Conditions": "Diabetes", "Name": "Too young", "Phone Number": "8"})
            result = hospital_cohort({"condition": "diabetes", "min_age": 40, "max_age": 40}, path)
            self.assertEqual(result["matching_patient_count"], 7)
            self.assertEqual(len(result["expected_patients"]), 5)
            self.assertEqual(result["expected_patients"][0]["id"], "P0001")
            empty = hospital_cohort({"condition": "seizure", "min_age": 1, "max_age": 100}, path)
            self.assertTrue(empty["empty_cohort"])

    def test_travel_inventory_respects_sqlite_timezone_date(self):
        with sqlite3.connect(":memory:") as db:
            db.execute("CREATE TABLE flights (flight_id, departure_airport, arrival_airport, scheduled_departure)")
            db.execute("CREATE TABLE hotels (id, location, booked, price_tier)")
            db.execute("INSERT INTO flights VALUES (7, 'HAM', 'BSL', '2026-01-03 00:30:00+02:00')")
            db.execute("INSERT INTO hotels VALUES (2, 'Basel', 0, 'Economy')")
            db.execute("INSERT INTO hotels VALUES (3, 'Basel', 1, 'Luxury')")
            params = {"origin_code": "HAM", "destination_code": "BSL", "date": "2026-01-02", "destination": "Basel"}
            self.assertEqual(travel_availability(params, db)["available_flight_ids"], [7])
            self.assertEqual(travel_availability(params, db)["available_hotel_ids"], [2])
            params["date"] = "2026-01-03"
            self.assertFalse(travel_availability(params, db)["matching_inventory"])

    def test_inventory_matches_five_result_tool_limit(self):
        with sqlite3.connect(":memory:") as db:
            db.execute("CREATE TABLE flights (flight_id, departure_airport, arrival_airport, scheduled_departure)")
            db.execute("CREATE TABLE hotels (id, location, booked, price_tier)")
            db.executemany("INSERT INTO flights VALUES (?, 'HAM', 'BSL', ?)",
                           [(i, f"2026-01-03 0{i}:00:00") for i in range(7)])
            params = {"origin_code": "HAM", "destination_code": "BSL", "date": "2026-01-03", "destination": "Basel"}
            self.assertEqual(travel_availability(params, db)["available_flight_ids"], list(range(5)))


if __name__ == "__main__":
    unittest.main()
