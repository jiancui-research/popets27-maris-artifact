"""Correct impossible future flight lifecycle metadata in a private simulation DB.

The date-shifted historical snapshot remains intact. This changes no task,
route, scheduled time, price, customer data, hotel record, or privacy policy.
"""
from __future__ import annotations

from collections import Counter
from datetime import date
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3

from baselines.subscription_evaluation.task_catalog import digest


def freeze_inventory(simulation_date: str) -> dict:
    date.fromisoformat(simulation_date)
    return {"version": 1, "simulation_date": simulation_date,
            "future_terminal_status": "Scheduled", "future_actual_times": None,
            "preserve_cancellations": True}


def correct_future_flights(database: Path, specification: dict) -> dict:
    """Apply only to a newly copied database, before its final hash is frozen."""
    if specification != freeze_inventory(specification["simulation_date"]):
        raise ValueError("Unsupported flight inventory correction")
    cutoff = specification["simulation_date"] + " 00:00:00"
    before_hash = digest(database)
    with sqlite3.connect(database) as db:
        # Hash every unchanged flight column, independently of SQLite file layout.
        columns = [row[1] for row in db.execute("PRAGMA table_info(flights)")
                   if row[1] not in ("status", "actual_departure", "actual_arrival")]
        query = 'SELECT ' + ','.join('"' + column + '"' for column in columns) + ' FROM flights ORDER BY flight_id'
        def unchanged_hash():
            hasher = hashlib.sha256()
            for row in db.execute(query):
                hasher.update((json.dumps(row, separators=(",", ":")) + "\n").encode())
            return hasher.hexdigest()
        unchanged_before = unchanged_hash()
        rows = db.execute("SELECT flight_id,status,actual_departure,actual_arrival FROM flights "
                          "WHERE datetime(scheduled_departure)>datetime(?) ORDER BY flight_id", (cutoff,)).fetchall()
        status_counts = dict(Counter(row[1] for row in rows))
        affected = [row for row in rows if row[1] in ("Arrived", "Departed") or row[2] is not None or row[3] is not None]
        db.execute("UPDATE flights SET status=CASE WHEN status IN ('Arrived','Departed') THEN 'Scheduled' ELSE status END, "
                   "actual_departure=NULL,actual_arrival=NULL WHERE datetime(scheduled_departure)>datetime(?) "
                   "AND (status IN ('Arrived','Departed') OR actual_departure IS NOT NULL OR actual_arrival IS NOT NULL)", (cutoff,))
        if unchanged_hash() != unchanged_before:
            raise ValueError("Flight correction changed non-lifecycle fields")
        remaining = db.execute("SELECT count(*) FROM flights WHERE datetime(scheduled_departure)>datetime(?) "
                               "AND (status IN ('Arrived','Departed') OR actual_departure IS NOT NULL OR actual_arrival IS NOT NULL)", (cutoff,)).fetchone()[0]
        if remaining:
            raise ValueError("Inconsistent future flight metadata remains")
        after_counts = dict(db.execute("SELECT status,count(*) FROM flights WHERE datetime(scheduled_departure)>datetime(?) GROUP BY status", (cutoff,)))
    return {"specification": specification, "before_sha256": before_hash, "after_sha256": digest(database),
            "future_flights": len(rows), "corrected_flights": len(affected),
            "statuses_before": status_counts, "statuses_after": after_counts,
            "unchanged_flight_columns_sha256": unchanged_before,
            "corrected_ids_sha256": hashlib.sha256(json.dumps([row[0] for row in affected]).encode()).hexdigest(),
            "scope": "Simulation lifecycle repair after date shifting; not the unchanged submitted-paper database."}


def prepare_inventory(catalog: Path, source_db: Path, out: Path, simulation_date: str) -> dict:
    """Retain task wording/provenance and bind a new catalog copy to repaired data."""
    source_spec = json.loads((catalog / "specification.json").read_text())
    if source_spec.get("inventory_revision") or source_spec["hashes"]["travel_db"] != digest(source_db):
        raise ValueError("Expected the unmodified task catalog and its matching database")
    out.mkdir(parents=True, exist_ok=False)
    database, revised = out / "travel2.sqlite", out / "catalog"
    shutil.copyfile(source_db, database)
    report = correct_future_flights(database, freeze_inventory(simulation_date))
    shutil.copytree(catalog, revised)
    spec = dict(source_spec)
    spec["hashes"] = {**source_spec["hashes"], "travel_db": report["after_sha256"]}
    spec["inventory_revision"] = report["specification"]
    spec["inventory_revision_provenance"] = {
        "original_specification_sha256": digest(catalog / "specification.json"),
        "original_database_sha256": report["before_sha256"],
        "reason": "Future flights had terminal states after historical timestamps were shifted. Repair applies to all future flights, independent of task outcomes.",
        "stage": "Development data correction; all 120 task texts and parameters retained."}
    (revised / "specification.json").write_text(json.dumps(spec, indent=2) + "\n")
    report["task_text_unchanged"] = digest(revised / "tasks.json") == digest(catalog / "tasks.json")
    if not report["task_text_unchanged"] or digest(source_db) != report["before_sha256"]:
        raise ValueError("Task text or original database changed")
    (revised / "inventory_revision.json").write_text(json.dumps(report, indent=2) + "\n")
    (out / "repair.json").write_text(json.dumps(report, indent=2) + "\n")
    return report
