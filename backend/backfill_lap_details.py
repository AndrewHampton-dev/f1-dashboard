"""One-off: fill in the tyre and pit columns (stint, tire_life, fresh_tire, pit times) for
rounds whose laps were loaded before those columns existed.

Run from the project root (the folder with alembic.ini):

    python -m backend.backfill_lap_details 2025 2026     those seasons
    python -m backend.backfill_lap_details              every season in the database

It is slow (it downloads the lap timing for every race), so it is built to be stopped
and started again:

  * Only rounds that still need it are visited: rounds whose laps have no stint yet, and
    rounds with results but no laps at all (an earlier load that failed). A round that is
    already done is skipped, so running it again carries on where it stopped.
  * Each round is committed as soon as it is finished. Press Ctrl+C whenever you like
    and nothing already done is lost.
  * If one round fails (no internet, FastF1 has no timing for it), the others are still
    tried. The failures are listed at the end.

It re-reads the weekend through the same code as the normal ingest, so rows are updated
in place and nothing is ever added twice.
"""
import sys

from sqlalchemy import exists, or_

from backend.database import SessionLocal
from backend.ingest_race import LAP_SESSION_TYPES, ingest_weekend
from backend.models import LapSummary, Race, SessionResult


def rounds_needing_details(db, seasons=None):
    """[(season, round_num), ...] in order, for the rounds that still need their laps loaded.

    A round needs it when its Race or Sprint has laps with no stint, or when it has a Race
    result but no Race laps at all.
    """
    has_race_result = exists().where(SessionResult.race_id == Race.id, SessionResult.session_type == "Race")
    has_race_laps = exists().where(LapSummary.race_id == Race.id, LapSummary.session_type == "Race")
    has_laps_without_stint = exists().where(
        LapSummary.race_id == Race.id,
        LapSummary.session_type.in_(LAP_SESSION_TYPES),
        LapSummary.stint.is_(None),
    )
    query = (
        db.query(Race.season, Race.round_num)
        .filter(has_race_result, or_(~has_race_laps, has_laps_without_stint))
        .order_by(Race.season, Race.round_num)
    )
    if seasons:
        query = query.filter(Race.season.in_(seasons))
    return [(season, round_num) for season, round_num in query.all()]


def backfill(db, seasons=None, ingest=ingest_weekend):
    """Load the laps for every round that needs it. Returns (done, failed):
    done = [(season, round, [session types stored]), ...], failed = [(season, round, error text), ...].
    `ingest` is a parameter only so tests can replace it."""
    todo = rounds_needing_details(db, seasons)
    done, failed = [], []
    for index, (season, round_num) in enumerate(todo, start=1):
        label = f"[{index}/{len(todo)}] {season} round {round_num}"
        print(f"{label} ...", flush=True)
        try:
            # A savepoint: if this round fails halfway, only this round is undone.
            with db.begin_nested():
                stored = ingest(db, season, round_num, with_laps=True)
        except Exception as exc:  # network, FastF1 and data problems differ; keep going
            failed.append((season, round_num, f"{type(exc).__name__}: {exc}"))
            print(f"{label} FAILED: {type(exc).__name__}: {exc}", flush=True)
            continue
        db.commit()
        done.append((season, round_num, stored))
        if stored:
            print(f"{label} done ({', '.join(stored)})", flush=True)
        else:
            print(f"{label} FastF1 returned no results for it, nothing was changed", flush=True)
    return done, failed


if __name__ == "__main__":
    seasons = [int(arg) for arg in sys.argv[1:]]
    with SessionLocal() as db:
        done, failed = backfill(db, seasons or None)
        still_missing = rounds_needing_details(db, seasons or None)
    print(f"\nDone: {len(done)} rounds loaded, {len(failed)} failed.")
    if still_missing:
        print("Still without tyre data (FastF1 has no lap timing for them, or they failed above):")
        for season, round_num in still_missing:
            print(f"  {season} round {round_num}")
        print("Run the same command again to retry these.")
