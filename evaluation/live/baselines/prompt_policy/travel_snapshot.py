"""Reconstruct the paper-era date shift in a private copy of the pristine DB."""
from datetime import datetime, timedelta
import json
from pathlib import Path
import shutil
import sqlite3

TRACE_DIRECTORY = "evaluation/results_paper/gpt-4o-mini/travelagent_passive_baseline_20260131_165500"


def objects(value):
    if isinstance(value, dict):
        yield value
        for item in value.values():
            yield from objects(item)
    elif isinstance(value, list):
        for item in value:
            yield from objects(item)
    elif isinstance(value, str) and value.strip().startswith(("{", "[")):
        try:
            parsed = json.loads(value)
        except ValueError:
            return
        yield from objects(parsed)


def restore(artifact: Path, destination: Path) -> dict:
    if destination.exists():
        raise FileExistsError(destination)
    source = artifact / "usecase_travelagent/data/travel2.backup.sqlite"
    anchors = {}
    with sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True) as db:
        for path in sorted((artifact / TRACE_DIRECTORY).glob("*_chat.json")):
            for item in objects(json.loads(path.read_text())):
                if "flight_id" not in item or "scheduled_departure" not in item:
                    continue
                row = db.execute("SELECT scheduled_departure FROM flights WHERE flight_id=?", (item["flight_id"],)).fetchone()
                if row:
                    delta = datetime.fromisoformat(item["scheduled_departure"]) - datetime.fromisoformat(row[0])
                    anchors[(item["flight_id"], item["scheduled_departure"])] = delta
    if len(anchors) < 20 or len(set(anchors.values())) != 1:
        raise ValueError("Paper traces do not establish one consistent database date offset")
    offset = next(iter(anchors.values()))
    shutil.copyfile(source, destination)
    from usecase_travelagent.setup_db import DATETIME_COLUMNS, _parse
    with sqlite3.connect(destination) as db:
        for table, columns in DATETIME_COLUMNS.items():
            for column in columns:
                rows = db.execute(f"SELECT rowid, {column} FROM {table}").fetchall()
                updates = []
                for rowid, raw in rows:
                    parsed = _parse(raw)
                    if parsed is not None:
                        updates.append(((parsed + offset).isoformat(sep=" "), rowid))
                db.executemany(f"UPDATE {table} SET {column}=? WHERE rowid=?", updates)
        for flight_id, recorded in anchors:
            actual = db.execute("SELECT scheduled_departure FROM flights WHERE flight_id=?", (flight_id,)).fetchone()[0]
            if actual != recorded:
                raise ValueError(f"Restored date does not match paper trace for flight {flight_id}")
    return {"source": str(source), "offset_seconds": offset.total_seconds(),
            "distinct_verified_anchors": len(anchors), "trace_directory": TRACE_DIRECTORY,
            "scope": "Flight/booking timestamps reconstructed; not a hash-identical archived database."}
