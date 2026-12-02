"""Load a season's race calendar from FastF1 into dim_races.

Run from the project root:
    python -m backend.Load_Schedule 2026

Safe to re-run: existing races are updated in place (same id, so results that
point at them stay linked) and missing ones are inserted.
"""
import sys

import fastf1
import pandas as pd
from sqlalchemy.orm import Session

from backend.Common import bulk_upsert, to_int
from backend.database import SessionLocal
from backend.models import Race


def schedule_to_rows(schedule: pd.DataFrame, season: int) -> list[dict]:
    """Turn a FastF1 event schedule into dim_races rows. No database, no network."""
    rows = []
    for _, event in schedule.iterrows():
        # EventDate is the date of the event's last session (the race), in UTC.
        # It can be missing for some backends, so allow None.
        event_date = event["EventDate"]
        rows.append({
            "season": season,
            "round_num": to_int(event["RoundNumber"]),
            "race_name": event["EventName"],
            "circuit_name": event["Location"],
            "event_date": None if pd.isna(event_date) else event_date.date(),
        })
    return rows


def load_schedule(db: Session, season: int, schedule: pd.DataFrame) -> int:
    """Insert or update one row per race. Flushes but does not commit."""
    rows = schedule_to_rows(schedule, season)
    bulk_upsert(
        db, Race, rows,
        conflict_cols=["season", "round_num"],
        update_cols=["race_name", "circuit_name", "event_date"],
    )
    db.flush()
    return len(rows)


if __name__ == "__main__":
    season = int(sys.argv[1])
    schedule = fastf1.get_event_schedule(season, include_testing=False)
    with SessionLocal() as db:
        count = load_schedule(db, season, schedule)
        db.commit()
    print(f"Loaded {count} races for {season}")
