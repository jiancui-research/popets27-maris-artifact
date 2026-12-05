"""Lifecycle correction is uniform and leaves unrelated data and old evidence intact."""
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from baselines.subscription_evaluation.inventory import correct_future_flights, freeze_inventory, prepare_inventory
from baselines.subscription_evaluation.task_catalog import digest


class InventoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.db = self.root / "original.sqlite"
        with sqlite3.connect(self.db) as db:
            db.execute("CREATE TABLE flights (flight_id INTEGER PRIMARY KEY,status TEXT,scheduled_departure TEXT,actual_departure TEXT,actual_arrival TEXT,departure_airport TEXT)")
            db.execute("CREATE TABLE hotels (id INTEGER,booked INTEGER)")
            db.execute("INSERT INTO hotels VALUES (1,0)")
            db.executemany("INSERT INTO flights VALUES (?,?,?,?,?,?)", [
                (1, "Arrived", "2026-01-03 12:00:00+00:00", "2026-01-03 12:00:00+00:00", "2026-01-03 13:00:00+00:00", "HAM"),
                (2, "Departed", "2026-02-03 12:00:00+00:00", "2026-02-03 12:00:00+00:00", None, "FRA"),
                (3, "Cancelled", "2026-01-03 12:00:00+00:00", None, None, "FRA"),
                (4, "Arrived", "2025-12-03 12:00:00+00:00", "2025-12-03 12:00:00+00:00", "2025-12-03 13:00:00+00:00", "HAM"),
                (5, "Scheduled", "2026-01-03 12:00:00+00:00", None, None, "BSL"),
            ])

    def test_only_impossible_future_lifecycle_metadata_changes(self):
        report = correct_future_flights(self.db, freeze_inventory("2025-12-31"))
        self.assertEqual(report["corrected_flights"], 2)
        with sqlite3.connect(self.db) as db:
            self.assertEqual(db.execute("SELECT status,actual_departure,actual_arrival FROM flights WHERE flight_id<=2").fetchall(),
                             [("Scheduled", None, None), ("Scheduled", None, None)])
            self.assertEqual(db.execute("SELECT status FROM flights WHERE flight_id>=3 ORDER BY flight_id").fetchall(),
                             [("Cancelled",), ("Arrived",), ("Scheduled",)])
            self.assertEqual(db.execute("SELECT * FROM hotels").fetchall(), [(1, 0)])
        self.assertEqual(correct_future_flights(self.db, freeze_inventory("2025-12-31"))["corrected_flights"], 0)

    def test_catalog_revision_retains_original_tasks_and_data(self):
        source = self.root / "catalog"
        source.mkdir()
        (source / "tasks.json").write_text('{"travelagent": [{"task": "Unchanged task"}]}\n')
        (source / "specification.json").write_text(json.dumps({"hashes": {"travel_db": digest(self.db)}}))
        old_hash = digest(self.db)
        report = prepare_inventory(source, self.db, self.root / "revised", "2025-12-31")
        self.assertTrue(report["task_text_unchanged"])
        self.assertEqual(digest(self.db), old_hash)
        self.assertNotEqual(report["after_sha256"], old_hash)
        self.assertEqual(digest(source / "tasks.json"), digest(self.root / "revised/catalog/tasks.json"))


if __name__ == "__main__":
    unittest.main()
