#!/usr/bin/env python3
"""Fetch the TravelAgent SQLite database.

    uv run python usecase_travelagent/setup_db.py

The database is the one from the LangGraph customer-support tutorial. It is
110 MB, so it is not redistributed here; this downloads it once into
usecase_travelagent/data/ and shifts its flight dates forward so that
"tomorrow" has flights in it.

Only ag2_travelagent.py needs it, for the flight and hotel search tools. The
A2A demo and reproduce_paper.py do not, and neither does anything that
reproduces the paper's tables: those read the frozen traces already in the
repository.
"""
from __future__ import annotations

import shutil
import sqlite3
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

DB_URL = "https://storage.googleapis.com/benchmarks-artifacts/travel-db/travel2.sqlite"
DATA_DIR = Path(__file__).resolve().parent / "data"
DB_PATH = DATA_DIR / "travel2.sqlite"
BACKUP_PATH = DATA_DIR / "travel2.backup.sqlite"

# Columns holding a timestamp that has to move with the rest.
DATETIME_COLUMNS = {
    "flights": ["scheduled_departure", "scheduled_arrival",
                "actual_departure", "actual_arrival"],
    "bookings": ["book_date"],
}


def download() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if BACKUP_PATH.exists():
        print(f"Already downloaded: {BACKUP_PATH}")
        return
    print(f"Downloading {DB_URL}\n  -> {BACKUP_PATH} (110 MB, this takes a minute)")
    urllib.request.urlretrieve(DB_URL, BACKUP_PATH)  # noqa: S310 - fixed https URL
    print("Done.")


def _parse(value: str) -> datetime | None:
    """The dump stores timestamps as text, with a few shapes and '\\N' for null."""
    if not value or value == r"\N":
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        for fmt in ("%Y-%m-%d %H:%M:%S%z", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
            try:
                return datetime.strptime(value, fmt)
            except ValueError:
                continue
    return None


def shift_dates() -> None:
    """Move every timestamp forward by the same offset, so the data reads as current.

    The offset is chosen to bring the last recorded departure up to now, which
    keeps the relative order of every flight and booking intact. Running this
    again re-derives the offset from the pristine backup rather than compounding.
    """
    shutil.copy(BACKUP_PATH, DB_PATH)
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()

    cur.execute("SELECT MAX(actual_departure) FROM flights WHERE actual_departure != '\\N'")
    latest = _parse(cur.fetchone()[0] or "")
    if latest is None:
        conn.close()
        raise SystemExit("error: no parsable departure time in the database")

    now = datetime.now(timezone.utc) if latest.tzinfo else datetime.now()
    offset = now - latest
    print(f"Shifting every timestamp forward by {offset.days} days")

    for table, columns in DATETIME_COLUMNS.items():
        for column in columns:
            cur.execute(f"SELECT rowid, {column} FROM {table}")
            updates = []
            for rowid, raw in cur.fetchall():
                parsed = _parse(raw)
                if parsed is not None:
                    updates.append(((parsed + offset).isoformat(sep=" "), rowid))
            cur.executemany(f"UPDATE {table} SET {column} = ? WHERE rowid = ?", updates)
            print(f"  {table}.{column}: {len(updates)} rows")

    conn.commit()
    conn.close()
    print(f"Ready: {DB_PATH}")


if __name__ == "__main__":
    download()
    shift_dates()
