"""Queries behind the Tire & Pit Strategy page: each driver's stints (sets of tyres), their
tyre life, and their pit stops, for one race.

Where the numbers come from (the lap table's stint / tire_life / fresh_tire / pit_in_time_ms /
pit_out_time_ms columns, filled in by the ingest):
- A stint is all the laps with the same stint number. That is what the old page did, and it
  is why two HARD sets in a row stay two stints (grouping by compound would merge them).
- A stint's compound is the first compound recorded in it (the old page used the first lap's).
- A pit stop is a lap with a pit-in time. Its duration is the pit-out time on the NEXT lap
  minus that pit-in time: the whole time in the pit lane (about 20 s), not the 2-3 s the car
  is stationary. Under a red flag it can be minutes.

Only the Race session is used.
"""
from sqlalchemy.orm import Session

from backend.head_to_head import NoResultsError
from backend.models import Driver, LapSummary, Race, SessionResult
from backend.tire_schemas import (
    DriverStrategy,
    PitStopRow,
    RaceStrategy,
    StintRow,
    StrategyLap,
)


def _first_known(values):
    """The first value that is not None (or None when they all are)."""
    return next((v for v in values if v is not None), None)


def build_stints(laps: list[LapSummary]) -> list[StintRow]:
    """Group one driver's laps (all with a stint number, in lap order) into stints."""
    by_stint: dict[int, list[LapSummary]] = {}
    for lap in laps:
        by_stint.setdefault(lap.stint, []).append(lap)

    stints = []
    for number in sorted(by_stint):
        group = by_stint[number]  # still in lap order
        fresh = group[0].fresh_tire
        stints.append(StintRow(
            stint=number,
            compound=_first_known(lap.tire_compound for lap in group),
            start_lap=group[0].lap_number,
            end_lap=group[-1].lap_number,
            laps=len(group),
            start_tire_life=group[0].tire_life,
            end_tire_life=group[-1].tire_life,
            fresh_tire=fresh if fresh is not None else _first_known(lap.fresh_tire for lap in group),
        ))
    return stints


def build_pit_stops(all_laps: list[LapSummary]) -> list[PitStopRow]:
    """One pit stop for every lap that has a pit-in time. all_laps: one driver's laps in lap order."""
    by_number = {lap.lap_number: lap for lap in all_laps}
    stops = []
    for lap in all_laps:
        if lap.pit_in_time_ms is None:
            continue
        out_lap = by_number.get(lap.lap_number + 1)
        out_time = out_lap.pit_out_time_ms if out_lap is not None else None
        duration = None
        # out < in would mean the two times don't belong together; show no duration then.
        if out_time is not None and out_time >= lap.pit_in_time_ms:
            duration = out_time - lap.pit_in_time_ms
        stops.append(PitStopRow(
            stop_number=len(stops) + 1,
            lap=lap.lap_number,
            in_time_ms=lap.pit_in_time_ms,
            out_time_ms=out_time if duration is not None else None,
            duration_ms=duration,
            fitted_compound=out_lap.tire_compound if out_lap is not None else None,
        ))
    return stops


def get_race_strategy(db: Session, season: int, round_num: int) -> RaceStrategy:
    """Every driver's stints, tyre life and pit stops for the race.

    Raises NoResultsError if the race doesn't exist, has no lap data, or its laps were loaded
    before the tyre columns existed (the message says which, and what to run).
    """
    race = db.query(Race).filter(Race.season == season, Race.round_num == round_num).one_or_none()
    if race is None:
        raise NoResultsError(f"No race with round {round_num} in season {season}")

    rows = (
        db.query(LapSummary, Driver)
        .join(Driver, Driver.id == LapSummary.driver_id)
        .filter(LapSummary.race_id == race.id, LapSummary.session_type == "Race")
        .order_by(LapSummary.lap_number)
        .all()
    )
    if not rows:
        raise NoResultsError(f"No lap data has been loaded for the {race.race_name} {season}")

    laps_of: dict[int, list[LapSummary]] = {}
    drivers: dict[int, Driver] = {}
    for lap, driver in rows:
        laps_of.setdefault(driver.id, []).append(lap)
        drivers[driver.id] = driver

    with_tyre_data = [i for i, laps in laps_of.items() if any(lap.stint is not None for lap in laps)]
    if not with_tyre_data:
        raise NoResultsError(
            f"The laps of the {race.race_name} {season} were loaded before tyre and pit data was "
            f"stored. Run:  python -m backend.backfill_lap_details {season}")

    finishing_position = dict(
        db.query(SessionResult.driver_id, SessionResult.position_finished)
        .filter(SessionResult.race_id == race.id, SessionResult.session_type == "Race")
        .all()
    )

    def finishing_order(driver_id: int):
        position = finishing_position.get(driver_id)
        # No position (not classified, or no result row) goes last; ties by name.
        return (position is None, position or 0, drivers[driver_id].full_name)

    result = []
    for driver_id in sorted(with_tyre_data, key=finishing_order):
        all_laps = laps_of[driver_id]
        stint_laps = [lap for lap in all_laps if lap.stint is not None]
        driver = drivers[driver_id]
        result.append(DriverStrategy(
            driver_ref=driver.driver_ref,
            code=driver.code,
            full_name=driver.full_name,
            stints=build_stints(stint_laps),
            pit_stops=build_pit_stops(all_laps),
            laps=[
                StrategyLap(lap_number=lap.lap_number, stint=lap.stint,
                            tire_compound=lap.tire_compound, tire_life=lap.tire_life)
                for lap in stint_laps
            ],
        ))
    return RaceStrategy(
        season=season,
        round_num=round_num,
        race_name=race.race_name,
        total_laps=max(lap.lap_number for laps in laps_of.values() for lap in laps),
        drivers=result,
    )
