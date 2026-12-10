"""Backfill missing Driver.nationality values in PostgreSQL without re-ingesting races.

Run from the project root:
    python -m backend.backfill_nationalities
    python -m backend.backfill_nationalities --dry-run
    python -m backend.backfill_nationalities --overwrite
"""
import argparse
import os

import fastf1 as ff1
from fastf1.ergast import Ergast
from sqlalchemy import or_

from backend.database import SessionLocal
from backend.ingest_race import DRIVER_NATIONALITIES
from backend.models import Driver, Race

os.makedirs("fastf1_cache", exist_ok=True)
ff1.Cache.configure(cache_dir="fastf1_cache")


def _build_ergast_lookup(seasons: list[int]) -> dict[str, str]:
    """Build a combined {driver_ref: nationality} dictionary across all given seasons,
    plus a full-history Ergast fallback for older/reserve drivers."""
    ergast = Ergast()
    lookup: dict[str, str] = {}

    for season in sorted(seasons):
        try:
            df = ergast.get_driver_info(season=season)
            if df is not None and not df.empty:
                lookup.update(dict(zip(df["driverId"], df["driverNationality"])))
        except Exception as exc:
            print(f"Warning: could not fetch Ergast driver info for {season}: {exc}")

    # Full-history fallback (limit=1000 covers all F1 drivers in Ergast)
    try:
        all_df = ergast.get_driver_info(limit=1000)
        if all_df is not None and not all_df.empty:
            for driver_id, nat in zip(all_df["driverId"], all_df["driverNationality"]):
                lookup.setdefault(driver_id, nat)
    except Exception as exc:
        print(f"Warning: could not fetch full Ergast driver list: {exc}")

    return lookup


def backfill_nationalities(*, dry_run: bool = False, overwrite: bool = False) -> int:
    """Populate missing nationalities in dim_drivers. Returns count of updated rows."""
    with SessionLocal() as db:
        seasons = [row[0] for row in db.query(Race.season).distinct().all() if row[0] is not None]
        if not seasons:
            print("No seasons found in races table; falling back to Ergast full driver list.")

        query = db.query(Driver)
        if not overwrite:
            query = query.filter(or_(Driver.nationality.is_(None), Driver.nationality == ""))

        drivers = query.order_by(Driver.id).all()
        if not drivers:
            print("All drivers already have a nationality populated.")
            return 0

        print(f"Found {len(drivers)} driver(s) to check across seasons {sorted(seasons)}...")
        ergast_map = _build_ergast_lookup(seasons)

        updated = 0
        unresolved = []

        for driver in drivers:
            nationality = (
                ergast_map.get(driver.driver_ref)
                or DRIVER_NATIONALITIES.get(driver.code)
                or ""
            )

            if not nationality:
                unresolved.append(f"{driver.full_name} ({driver.code} / {driver.driver_ref})")
                continue

            if driver.nationality != nationality:
                print(
                    f"  [{driver.code}] {driver.full_name}: "
                    f"{driver.nationality!r} -> {nationality!r}"
                )
                driver.nationality = nationality
                updated += 1

        if dry_run:
            db.rollback()
            print(f"\nDry run complete: {updated} driver(s) would be updated.")
        else:
            db.commit()
            print(f"\nCommitted updates for {updated} driver(s).")

        if unresolved:
            print("\nCould not resolve nationality for:")
            for item in unresolved:
                print(f"  - {item}")

        return updated


def main():
    parser = argparse.ArgumentParser(
        description="Backfill missing driver nationalities in PostgreSQL from Ergast."
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview changes without committing them to the database.",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Re-evaluate and overwrite existing non-empty nationalities too.",
    )
    args = parser.parse_args()
    backfill_nationalities(dry_run=args.dry_run, overwrite=args.overwrite)


if __name__ == "__main__":
    main()
