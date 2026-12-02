"""One-off: fill in classified_position for rounds that are already in the database.

Run from the project root (the folder with alembic.ini):

    python -m backend.backfill_classified_position           every round in the database
    python -m backend.backfill_classified_position 2026      one season only

It re-reads each stored round from FastF1 with results only (no laps), through the
same code the normal ingest uses, and updates the rows in place. Nothing is added
twice, so it is safe to stop and run again. Each round is committed on its own.
"""
import sys

from backend.database import SessionLocal
from backend.ingest_race import ingest_weekend
from backend.models import Race


def backfill(db, season=None, ingest=ingest_weekend):
    """Returns [(season, round, [session types stored]), ...]. `ingest` is a parameter
    only so tests can replace it."""
    query = db.query(Race.season, Race.round_num).order_by(Race.season, Race.round_num)
    if season is not None:
        query = query.filter(Race.season == season)

    done = []
    for year, round_num in query.all():
        stored = ingest(db, year, round_num, with_laps=False)
        db.commit()
        done.append((year, round_num, stored))
        print(f"{year} round {round_num}: {', '.join(stored) or 'nothing available'}")
    return done


if __name__ == "__main__":
    season = int(sys.argv[1]) if len(sys.argv) > 1 else None
    with SessionLocal() as db:
        done = backfill(db, season)
    print(f"Done: {len(done)} rounds refreshed.")
