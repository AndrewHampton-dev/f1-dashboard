"""Load one race weekend from FastF1 into the database.

Run from the project root:
    python -m backend.ingest_race 2025 1        (season, round)

A weekend is up to three sessions: Qualifying, the Sprint (sprint weekends only)
and the Race. A driver has one result row per session, so every row is stored
with its session_type and rows are matched on (driver, race, session_type).

Safe to re-run: existing rows are updated in place.
"""

import os
import sys

import functools
import fastf1 as ff1
from fastf1.ergast import Ergast
import pandas as pd
from fastf1.exceptions import DataNotLoadedError
from datetime import datetime, date, timezone

from backend.Common import bulk_upsert, to_int, to_ms
from backend.database import SessionLocal
from backend.models import Constructor, Driver, LapSummary, Race, SessionResult

os.makedirs('fastf1_cache', exist_ok=True)
ff1.Cache.configure(cache_dir='fastf1_cache')  # enable_cache() is deprecated

# FastF1 session identifier -> the session_type stored in the database.
# Sprint Shootout / Sprint Qualifying are deliberately not stored.
SESSION_TYPES = {"Q": "Qualifying", "S": "Sprint", "R": "Race"}
LAP_SESSION_TYPES = ("Race", "Sprint")  # laps are only kept for these
LAP_BATCH = 5000


# Fallback for brand-new rookies or FP1-only drivers not yet indexed in Ergast
DRIVER_NATIONALITIES = {
    "NOR": "British", "PIA": "Australian", "VER": "Dutch", "RUS": "British",
    "TSU": "Japanese", "ALB": "Thai", "LEC": "Monegasque", "HAM": "British",
    "GAS": "French", "SAI": "Spanish", "HAD": "French", "ALO": "Spanish",
    "STR": "Canadian", "DOO": "Australian", "BOR": "Brazilian", "ANT": "Italian",
    "HUL": "German", "LAW": "New Zealander", "OCO": "French", "BEA": "British",
    "COL": "Argentine", "LIN": "British", "PER": "Mexican", "BOT": "Finnish",
    "HIR": "Japanese", "CAM": "Brazilian",
}

# Maps ISO-3 CountryCode from session.results if Ergast fails
COUNTRY_CODE_TO_NATIONALITY = {
    "GBR": "British", "AUS": "Australian", "NED": "Dutch", "JPN": "Japanese",
    "THA": "Thai", "MON": "Monegasque", "FRA": "French", "ESP": "Spanish",
    "CAN": "Canadian", "BRA": "Brazilian", "ITA": "Italian", "GER": "German",
    "NZL": "New Zealander", "ARG": "Argentine", "MEX": "Mexican", "FIN": "Finnish",
    "USA": "American", "CHN": "Chinese", "DEN": "Danish", "SWE": "Swedish",
    "AUT": "Austrian", "BEL": "Belgian", "SUI": "Swiss", "IND": "Indian",
}


def _check_session_type(session_type):
    if session_type not in SESSION_TYPES.values():
        raise ValueError(
            f"session_type must be one of {sorted(SESSION_TYPES.values())}, got {session_type!r}")


def _clean_driver_ref(value):
    """FastF1 leaves DriverId empty (NaN, or the text 'nan') for a driver it couldn't
    match to its results source. Returns None for those, so no driver is ever
    created with the id 'nan'."""
    if value is None or pd.isna(value):
        return None
    text = str(value).strip()
    return None if text.lower() in ("", "nan", "none") else text


def _clean_classified_position(value):
    """FastF1's official classification for one driver, as text: a number when he was
    classified ("17"), otherwise "R" retired, "N" not classified, "D" disqualified,
    "E" excluded, "W" withdrawn (this is also what a did-not-start gets) or "F" failed
    to qualify. Returns None when FastF1 gave nothing."""
    if value is None or pd.isna(value):
        return None
    text = str(value).strip()
    if text.lower() in ("", "nan", "none"):
        return None
    try:
        return str(int(float(text)))  # "17.0" -> "17"
    except ValueError:
        return text  # the letter codes


def _to_int_or_none(value):
    """to_int, but also accepts None (a column FastF1 didn't provide)."""
    return None if value is None else to_int(value)


def _clean_bool(value):
    """True / False, or None when FastF1 gave nothing (NaN). FastF1 reports FreshTyre as a
    bool, but it can be NaN when it doesn't know, and NaN must not be stored as True."""
    if value is None or pd.isna(value):
        return None
    return bool(value)


def _infer_season(results_df) -> int:
    """Extract the season year from FastF1's SessionResults parent session,
    falling back to the current UTC year if passed a plain DataFrame."""
    session = getattr(results_df, "session", None)
    if session is not None:
        event_date = getattr(session, "event", {}).get("EventDate")
        if event_date is not None and not pd.isna(event_date):
            return int(event_date.year)
    return datetime.now(timezone.utc).year


@functools.lru_cache(maxsize=None)
def _fetch_ergast_nationalities(season: int) -> dict[str, str]:
    """Fetch {driverId: driverNationality} for a given season from Ergast/Jolpica."""
    try:
        ergast = Ergast()
        drivers_df = ergast.get_driver_info(season=season)
        if drivers_df is not None and not drivers_df.empty:
            return dict(zip(drivers_df["driverId"], drivers_df["driverNationality"]))
    except Exception as exc:
        print(f"Warning: could not fetch Ergast driver info for {season}: {exc}")
    return {}


def _resolve_nationality(row, ergast_map: dict[str, str]) -> str:
    """Resolve nationality via Ergast -> CountryCode -> static code map -> ''."""
    driver_ref = _clean_driver_ref(row.DriverId)
    if driver_ref and driver_ref in ergast_map:
        return ergast_map[driver_ref]

    country_code = getattr(row, "CountryCode", None)
    if country_code and not pd.isna(country_code):
        code_clean = str(country_code).strip().upper()
        if code_clean in COUNTRY_CODE_TO_NATIONALITY:
            return COUNTRY_CODE_TO_NATIONALITY[code_clean]

    return DRIVER_NATIONALITIES.get(row.Abbreviation, "")


def upsert_drivers_and_teams(db, results_df):
    driver_ids, team_ids = {}, {}
    season = _infer_season(results_df)
    ergast_map = _fetch_ergast_nationalities(season)

    for row in results_df.itertuples():
        driver_ref = _clean_driver_ref(row.DriverId)
        nationality = _resolve_nationality(row, ergast_map)

        if driver_ref is not None:
            driver = db.query(Driver).filter_by(driver_ref=driver_ref).one_or_none()
        else:
            driver = db.query(Driver).filter_by(code=row.Abbreviation).one_or_none()
            if driver is None:
                raise ValueError(
                    f"FastF1 gave no driver id for {row.FullName} ({row.Abbreviation}) and no "
                    f"stored driver has that code, so they can't be created safely. Load a round "
                    f"where the id is present first, or add the driver to dim_drivers by hand.")
            print(f"Warning: no driver id for {row.FullName} ({row.Abbreviation}); "
                  f"using the stored driver with that code")

        if driver is None:
            driver = Driver(
                driver_ref=driver_ref,
                code=row.Abbreviation,
                number=to_int(row.DriverNumber),
                full_name=row.FullName,
                nationality=nationality,
            )
            db.add(driver)
            db.flush()
        else:
            driver.number = to_int(row.DriverNumber)
            driver.full_name = row.FullName
            if not driver.nationality and nationality:
                driver.nationality = nationality

        driver_ids[row.Abbreviation] = driver.id

        if row.TeamName not in team_ids:
            team = db.query(Constructor).filter_by(name=row.TeamName).one_or_none()
            if team is None:
                team = Constructor(name=row.TeamName)
                db.add(team)
                db.flush()
            team_ids[row.TeamName] = team.id
    return driver_ids, team_ids


def upsert_race(db, session, year, round_num):
    # EventDate is the date of the weekend's last session (the race), in UTC.
    event_date = session.event["EventDate"]
    event_date = None if pd.isna(event_date) else event_date.date()

    race = db.query(Race).filter_by(season=year, round_num=round_num).one_or_none()
    if race is None:
        race = Race(
            season=year,
            round_num=round_num,
            race_name=session.event["EventName"],
            circuit_name=session.event['Location'],
            event_date=event_date,
        )
        db.add(race)
        db.flush()
    elif race.event_date is None and event_date is not None:
        race.event_date = event_date  # the calendar wasn't loaded first
    return race.id


def ingest_results(db, session, race_id, driver_ids, team_ids, *, session_type):
    """Store one session's results. session_type has no default on purpose: a row
    without one would never match the unique key, so re-runs would duplicate it."""
    _check_session_type(session_type)
    rows = []
    for r in session.results.itertuples():
        rows.append(
            {
                "driver_id": driver_ids[r.Abbreviation],
                "race_id": race_id,
                "session_type": session_type,
                "team_id": team_ids[r.TeamName],
                "grid_position": to_int(r.GridPosition),  # NaN in Qualifying => None
                "position_finished": to_int(r.Position),  # NaN => DNF/NC => None
                "points_scored": 0.0 if pd.isna(r.Points) else float(r.Points),
                # The column is NOT NULL, so a missing status is stored as "".
                "status": "" if pd.isna(r.Status) else str(r.Status),
                # The official classification: a number, or R / N / D / E / W / F.
                # It tells a real finish from a not-classified one (see head_to_head.py).
                "classified_position": _clean_classified_position(r.ClassifiedPosition),
            })
    bulk_upsert(
        db, SessionResult, rows,
        conflict_cols=["driver_id", "race_id", "session_type"],
        update_cols=["team_id", "grid_position", "position_finished", "points_scored", "status",
                     "classified_position"],
    )


def ingest_laps(db, session, race_id, driver_ids, *, session_type):
    """Store every lap of one session, including laps with no lap time.

    Untimed laps (the opening lap, laps cut short by a red flag...) are kept because the
    tyre page counts laps per stint and needs them; their lap_time_ms is NULL, and the
    lap analysis queries leave them out.
    """
    _check_session_type(session_type)
    rows = []
    for lap in session.laps.itertuples():
        rows.append(
            {
                "driver_id": driver_ids[lap.Driver],
                "race_id": race_id,
                "session_type": session_type,
                "lap_number": int(lap.LapNumber),
                "lap_time_ms": to_ms(lap.LapTime),
                "sector1_time_ms": to_ms(lap.Sector1Time),
                "sector2_time_ms": to_ms(lap.Sector2Time),
                "sector3_time_ms": to_ms(lap.Sector3Time),
                "tire_compound": None if pd.isna(lap.Compound) else lap.Compound,
                # Tyres and pit stops. getattr(..., None): a column FastF1 doesn't have for
                # some old session gives NULL instead of crashing the whole load.
                "stint": _to_int_or_none(getattr(lap, "Stint", None)),
                "tire_life": _to_int_or_none(getattr(lap, "TyreLife", None)),
                "fresh_tire": _clean_bool(getattr(lap, "FreshTyre", None)),
                "pit_in_time_ms": to_ms(getattr(lap, "PitInTime", None)),
                "pit_out_time_ms": to_ms(getattr(lap, "PitOutTime", None)),
            }
        )
    # Batching because while Lap data is ~1200 rows/races, the seasons can get big
    for i in range(0, len(rows), LAP_BATCH):
        bulk_upsert(
            db, LapSummary, rows[i:i + LAP_BATCH],
            conflict_cols=["driver_id", "race_id", "session_type", "lap_number"],
            update_cols=["lap_time_ms", "sector1_time_ms", "sector2_time_ms",
                         "sector3_time_ms", "tire_compound",
                         "stint", "tire_life", "fresh_tire", "pit_in_time_ms", "pit_out_time_ms"],
        )


def ingest_weekend(db, year, round_num, *, with_laps=True):
    """Load Qualifying, the Sprint (if the weekend has one) and the Race.

    Flushes but does not commit. Returns the session types that were stored.
    A session with no results yet (not run, or not published) is skipped.
    with_laps=False stores the results only: much quicker, for refreshing a column
    on rounds that are already loaded (see backfill_classified_position.py).
    """
    event = ff1.get_event(year, round_num)
    identifiers = ["Q", "R"]
    if "sprint" in str(event["EventFormat"]):  # sprint, sprint_shootout, sprint_qualifying
        identifiers.insert(1, "S")

    race_id = None
    stored = []
    for identifier in identifiers:
        session_type = SESSION_TYPES[identifier]
        session = ff1.get_session(year, round_num, identifier)
        wants_laps = with_laps and session_type in LAP_SESSION_TYPES
        session.load(laps=wants_laps, telemetry=False, weather=False, messages=False)
        if session.results.empty:
            print(f"Skipping {session_type}: no results available yet")
            continue

        if race_id is None:
            race_id = upsert_race(db, session, year, round_num)
        driver_ids, team_ids = upsert_drivers_and_teams(db, session.results)
        ingest_results(db, session, race_id, driver_ids, team_ids, session_type=session_type)
        if wants_laps:
            try:
                ingest_laps(db, session, race_id, driver_ids, session_type=session_type)
            except DataNotLoadedError:
                # FastF1 logged "Failed to load timing data!" and carried on without
                # laps. The results are still worth keeping, so skip only the laps.
                print(f"Skipping {session_type} laps: FastF1 could not load the lap timing data")
        stored.append(session_type)
    db.flush()
    return stored


if __name__ == "__main__":
    year, round_num = int(sys.argv[1]), int(sys.argv[2])
    with SessionLocal() as db:
        stored = ingest_weekend(db, year, round_num)
        db.commit()
    print(f"Stored {', '.join(stored) or 'nothing'} for {year} round {round_num}")
