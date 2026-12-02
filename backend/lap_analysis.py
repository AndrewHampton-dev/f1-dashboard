"""Queries and rules behind the Lap Analysis page: every driver's laps in one race,
which of them are "quick laps", and each driver's best and ideal sectors.

- A quick lap is faster than 107% of that driver's best lap (FastF1's pick_quicklaps).
- A driver's best lap is the one with the lowest lap time (FastF1's pick_fastest). FastF1
  also skips laps whose time was deleted; the database doesn't store that, so it can't.
- The theoretical ideal lap takes the best of each sector over the quick laps.

Only the Race session is used (Sprint laps are stored but not shown by this page).
"""
from sqlalchemy import exists
from sqlalchemy.orm import Session

from backend.head_to_head import NoResultsError
from backend.lap_schemas import (
    BestLap,
    DriverLaps,
    DriverSectors,
    LapRow,
    RaceLaps,
    RaceOption,
    RaceSectors,
    SectorTimes,
)
from backend.models import Driver, LapSummary, Race, SessionResult

QUICK_LAP_PERCENT = 107


def is_quick_lap(lap_ms: float, best_ms: float) -> bool:
    """True when the lap is faster than 107% of the best lap.

    Written as lap * 100 < best * 107 rather than lap < best * 1.07 so a lap that is
    exactly 107% is not let in by floating-point noise (60000 * 1.07 is
    64200.00000000001, which would wrongly include a 64200 lap).
    """
    return lap_ms * 100 < best_ms * QUICK_LAP_PERCENT


def get_races(db: Session, season: int) -> list[RaceOption]:
    """Races of the season that have Race results, in round order (fills the Track dropdown)."""
    has_results = exists().where(SessionResult.race_id == Race.id, SessionResult.session_type == "Race")
    # Untimed laps are stored too (the tyre page needs them), so "has laps" must mean timed ones.
    has_laps = exists().where(
        LapSummary.race_id == Race.id,
        LapSummary.session_type == "Race",
        LapSummary.lap_time_ms.isnot(None),
    )
    rows = (
        db.query(Race.round_num, Race.race_name, has_laps.label("has_laps"))
        .filter(Race.season == season, has_results)
        .order_by(Race.round_num)
        .all()
    )
    return [RaceOption(round_num=r.round_num, race_name=r.race_name, has_laps=bool(r.has_laps)) for r in rows]


def _find_race(db: Session, season: int, round_num: int) -> Race:
    race = db.query(Race).filter(Race.season == season, Race.round_num == round_num).one_or_none()
    if race is None:
        raise NoResultsError(f"No race with round {round_num} in season {season}")
    return race


def _laps_by_driver(db: Session, race: Race) -> list[tuple[Driver, list[LapSummary]]]:
    """Each driver's Race laps in lap order, drivers in finishing order.

    Drivers with no laps (did not start, no timing data) are left out. Laps with no
    lap time are left out too: the ingest stores them (the tyre page counts them), but they
    can't be compared with anything here.
    """
    rows = (
        db.query(LapSummary, Driver)
        .join(Driver, Driver.id == LapSummary.driver_id)
        .filter(
            LapSummary.race_id == race.id,
            LapSummary.session_type == "Race",
            LapSummary.lap_time_ms.isnot(None),
        )
        .order_by(LapSummary.lap_number)
        .all()
    )
    if not rows:
        raise NoResultsError(f"No lap data has been loaded for the {race.race_name} {race.season}")

    finishing_position = dict(
        db.query(SessionResult.driver_id, SessionResult.position_finished)
        .filter(SessionResult.race_id == race.id, SessionResult.session_type == "Race")
        .all()
    )
    laps_of: dict[int, list[LapSummary]] = {}
    drivers: dict[int, Driver] = {}
    for lap, driver in rows:
        laps_of.setdefault(driver.id, []).append(lap)
        drivers[driver.id] = driver

    def finishing_order(driver_id: int):
        position = finishing_position.get(driver_id)
        # No position (not classified, or no result row) goes last; ties by name.
        return (position is None, position or 0, drivers[driver_id].full_name)

    return [(drivers[i], laps_of[i]) for i in sorted(laps_of, key=finishing_order)]


def get_race_laps(db: Session, season: int, round_num: int) -> RaceLaps:
    """Every driver's laps in the race, each flagged quick or not.

    Raises NoResultsError if the race doesn't exist or has no lap data.
    """
    race = _find_race(db, season, round_num)
    by_driver = _laps_by_driver(db, race)

    drivers = []
    for driver, laps in by_driver:
        best = min(lap.lap_time_ms for lap in laps)  # the threshold comes from ALL his laps
        drivers.append(DriverLaps(
            driver_ref=driver.driver_ref,
            code=driver.code,
            full_name=driver.full_name,
            laps=[
                LapRow(
                    lap_number=lap.lap_number,
                    lap_time_ms=lap.lap_time_ms,
                    is_quick=is_quick_lap(lap.lap_time_ms, best),
                    tire_compound=lap.tire_compound,
                )
                for lap in laps
            ],
        ))
    return RaceLaps(
        season=season,
        round_num=round_num,
        race_name=race.race_name,
        total_laps=max(lap.lap_number for _, laps in by_driver for lap in laps),
        drivers=drivers,
    )


def _sector_summary(laps: list[LapSummary]) -> tuple[BestLap | None, SectorTimes | None]:
    """Best lap and ideal sectors from the laps that have all three sector times.

    The quick-lap limit here is 107% of the best of THOSE laps, so it can differ from the
    quick laps in get_race_laps when the driver's very best lap has no sector times.
    """
    complete = [
        lap for lap in laps
        if None not in (lap.sector1_time_ms, lap.sector2_time_ms, lap.sector3_time_ms)
    ]
    if not complete:
        return None, None

    best = min(complete, key=lambda lap: (lap.lap_time_ms, lap.lap_number))  # ties: first clocked
    quick = [lap for lap in complete if is_quick_lap(lap.lap_time_ms, best.lap_time_ms)]
    return (
        BestLap(
            lap_number=best.lap_number,
            lap_time_ms=best.lap_time_ms,
            sector1_ms=best.sector1_time_ms,
            sector2_ms=best.sector2_time_ms,
            sector3_ms=best.sector3_time_ms,
        ),
        SectorTimes(
            sector1_ms=min(lap.sector1_time_ms for lap in quick),
            sector2_ms=min(lap.sector2_time_ms for lap in quick),
            sector3_ms=min(lap.sector3_time_ms for lap in quick),
        ),
    )


def get_race_sectors(db: Session, season: int, round_num: int) -> RaceSectors:
    """Each driver's best lap and theoretical ideal sectors for the race.

    Same drivers and order as get_race_laps. A driver with no lap that has all three
    sector times gets best_lap=None and ideal=None. Raises NoResultsError if the race
    doesn't exist or has no lap data.
    """
    race = _find_race(db, season, round_num)
    drivers = []
    for driver, laps in _laps_by_driver(db, race):
        best_lap, ideal = _sector_summary(laps)
        drivers.append(DriverSectors(
            driver_ref=driver.driver_ref,
            code=driver.code,
            full_name=driver.full_name,
            best_lap=best_lap,
            ideal=ideal,
        ))
    return RaceSectors(season=season, round_num=round_num, race_name=race.race_name, drivers=drivers)
