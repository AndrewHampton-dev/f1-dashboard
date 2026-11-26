from dataclasses import dataclass

from sqlalchemy import and_, case, func, or_
from sqlalchemy.orm import Session

from backend.models import Constructor, Driver, Race, SessionResult
from backend.schemas import DriverOption, HeadToHead, TeamDrivers


class NoResultsError(Exception):
    """The driver has no race results in the requested season."""


# A "classified" finish: status is "Finished", "Lapped" or "+1 Lap", "+2 Laps", ...
# Anything else (Engine, Accident, Retired, Disqualified, ...) counts as a DNF.
# Compared in lower case so "Finished" and "finished" both match.
_status = func.lower(SessionResult.status)
CLASSIFIED = or_(_status == "finished", _status == "lapped", _status.like("+%lap%"))


def get_available_seasons(db: Session) -> list[int]:
    """Seasons with at least one Race result, newest first."""
    rows = (
        db.query(Race.season)
        .join(SessionResult, SessionResult.race_id == Race.id)
        .filter(SessionResult.session_type == "Race")
        .distinct()
        .order_by(Race.season.desc())
        .all()
    )
    return [row.season for row in rows]


def get_teams_and_drivers(db: Session, season: int) -> list[TeamDrivers]:
    """Every team in the season with the drivers who raced for it.

    A driver who changed teams mid-season appears under both.
    """
    rows = (
        db.query(
            Constructor.name.label("team"),
            Driver.driver_ref,
            Driver.code,
            Driver.full_name,
        )
        .select_from(SessionResult)
        .join(Driver, SessionResult.driver_id == Driver.id)
        .join(Constructor, SessionResult.team_id == Constructor.id)
        .join(Race, SessionResult.race_id == Race.id)
        .filter(Race.season == season, SessionResult.session_type.in_(["Race", "Sprint"]))
        .distinct()
        .order_by(Constructor.name, Driver.full_name)
        .all()
    )
    teams: dict[str, list[DriverOption]] = {}
    for row in rows:
        teams.setdefault(row.team, []).append(
            DriverOption(driver_ref=row.driver_ref, code=row.code, full_name=row.full_name)
        )
    return [TeamDrivers(team=team, drivers=drivers) for team, drivers in teams.items()]


@dataclass
class DriverSeasonStats:
    name: str
    team: str  # the last team they raced for that season
    races: int
    points: float  # Race + Sprint points, same as the championship standings
    wins: int  # Race wins only
    poles: int  # Qualifying P1
    dnfs: int
    avg_grid: float | None  # average Race grid slot, pit-lane starts (0) ignored
    avg_finish: float | None  # average finish, classified finishes only


def get_driver_season_stats(db: Session, season: int, driver_ref: str) -> DriverSeasonStats | None:
    """None if the driver doesn't exist or has no Race results that season."""
    driver = db.query(Driver).filter(Driver.driver_ref == driver_ref).first()
    if driver is None:
        return None

    is_race = SessionResult.session_type == "Race"
    totals = (
        db.query(
            func.count(case((is_race, 1))).label("races"),
            func.coalesce(
                func.sum(case((SessionResult.session_type.in_(["Race", "Sprint"]),
                               SessionResult.points_scored), else_=0.0)),
                0.0,
            ).label("points"),
            func.count(case((and_(is_race, SessionResult.position_finished == 1), 1))).label("wins"),
            func.count(case((and_(SessionResult.session_type == "Qualifying",
                                  SessionResult.position_finished == 1), 1))).label("poles"),
            func.count(case((and_(is_race, ~CLASSIFIED), 1))).label("dnfs"),
            func.avg(case((and_(is_race, SessionResult.grid_position > 0),
                           SessionResult.grid_position))).label("avg_grid"),
            func.avg(case((and_(is_race, CLASSIFIED, SessionResult.position_finished.isnot(None)),
                           SessionResult.position_finished))).label("avg_finish"),
        )
        .select_from(SessionResult)
        .join(Race, SessionResult.race_id == Race.id)
        .filter(SessionResult.driver_id == driver.id, Race.season == season)
        .one()
    )
    if totals.races == 0:
        return None

    last_team = (
        db.query(Constructor.name)
        .join(SessionResult, SessionResult.team_id == Constructor.id)
        .join(Race, SessionResult.race_id == Race.id)
        .filter(SessionResult.driver_id == driver.id, Race.season == season,
                SessionResult.session_type.in_(["Race", "Sprint"]))
        .order_by(Race.round_num.desc(), SessionResult.id.desc())
        .first()
    )

    return DriverSeasonStats(
        name=driver.full_name,
        team=last_team.name,
        races=totals.races,
        points=float(totals.points),
        wins=totals.wins,
        poles=totals.poles,
        dnfs=totals.dnfs,
        avg_grid=None if totals.avg_grid is None else float(totals.avg_grid),
        avg_finish=None if totals.avg_finish is None else float(totals.avg_finish),
    )


def get_head_to_head(db: Session, season: int, first_ref: str, second_ref: str) -> HeadToHead:
    """Compare two drivers over one season. Raises NoResultsError if either has no races."""
    first = get_driver_season_stats(db, season, first_ref)
    second = get_driver_season_stats(db, season, second_ref)
    for ref, stats in ((first_ref, first), (second_ref, second)):
        if stats is None:
            raise NoResultsError(f"No race results for '{ref}' in season {season}")

    return HeadToHead(
        first_driver_name=first.name,
        first_driver_team=first.team,
        first_driver_races=first.races,
        first_driver_points=first.points,
        first_driver_wins=first.wins,
        first_driver_poles=first.poles,
        first_driver_dnf=first.dnfs,
        first_driver_avg_grid_position=first.avg_grid,
        first_driver_avg_finish_position=first.avg_finish,
        second_driver_name=second.name,
        second_driver_team=second.team,
        second_driver_races=second.races,
        second_driver_points=second.points,
        second_driver_wins=second.wins,
        second_driver_poles=second.poles,
        second_driver_dnf=second.dnfs,
        second_driver_avg_grid_position=second.avg_grid,
        second_driver_avg_finish_position=second.avg_finish,
    )
