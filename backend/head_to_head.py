"""Queries behind the Driver Head-to-Head page: which seasons exist, who raced
for which team, and one driver's season stats.

Everything here reads fact_session_result, where session_type is "Race",
"Sprint" or "Qualifying".

stat_columns() is the one place that defines how races, points, wins, poles, DNFs
and the averages are counted. The Driver History page reuses it (see
driver_history.py), so a driver's season line and career line can't disagree.
"""
from dataclasses import dataclass

from sqlalchemy import and_, case, func, or_
from sqlalchemy.orm import Session

from backend.models import Constructor, Driver, Race, SessionResult
from backend.schemas import DriverOption, HeadToHead, TeamDrivers


class NoResultsError(Exception):
    """The driver has no race results in the requested season."""


# A "classified" finish: status is "Finished", "Lapped" or "+1 Lap", "+2 Laps", ...
# A driver who "Did not start" never raced, so that is not a DNF and the slot he was
# given on the grid is not a start.
# Any other status (Engine, Accident, Retired, Disqualified, ...) counts as a DNF.
# Compared in lower case so "Finished" and "finished" both match.
_status = func.lower(SessionResult.status)
CLASSIFIED = or_(_status == "finished", _status == "lapped", _status.like("+%lap%"))
DID_NOT_START = _status == "did not start"

# FastF1's official classification code (the classified_position column): a number when he
# was classified, otherwise R retired, N not classified, D, E, W, F. A row whose status
# still says "Lapped" or "Finished" but whose code is R or N is a not-classified (NC)
# result. It is not a DNF, but it is not a finish either, so it stays out of the average
# finish. A missing code (a row loaded before the column existed) counts as classified.
NOT_CLASSIFIED = func.coalesce(SessionResult.classified_position, "").in_(("R", "N"))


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


def stat_columns() -> list:
    """The aggregate columns behind every driver stat line.

    Use them in db.query(*stat_columns()).select_from(SessionResult).join(Race, ...),
    filtered to one driver, with or without a .group_by(). Each column is
    labelled, so a result row has .races, .points, .wins, .poles, .dnfs,
    .avg_qualifying, .avg_grid and .avg_finish. The conditional counts use "COUNT(CASE WHEN ... THEN 1
    END)": CASE gives NULL when the condition fails, and COUNT skips NULLs.
    """
    is_race = SessionResult.session_type == "Race"
    is_qualifying = SessionResult.session_type == "Qualifying"
    return [
        func.count(case((is_race, 1))).label("races"),
        func.coalesce(
            func.sum(case((SessionResult.session_type.in_(["Race", "Sprint"]),
                           SessionResult.points_scored), else_=0.0)),
            0.0,
        ).label("points"),
        func.count(case((and_(is_race, SessionResult.position_finished == 1), 1))).label("wins"),
        func.count(case((and_(is_qualifying, SessionResult.position_finished == 1), 1))).label("poles"),
        func.count(case((and_(is_race, ~CLASSIFIED, ~DID_NOT_START), 1))).label("dnfs"),
        # The average Qualifying result: every Qualifying session he has a position in, whether
        # or not he then started the race. (AVG skips the NULLs CASE gives to other sessions
        # and to a Qualifying row with no position.) It is not the starting grid below.
        func.avg(case((is_qualifying, SessionResult.position_finished))).label("avg_qualifying"),
        func.avg(case((and_(is_race, ~DID_NOT_START, SessionResult.grid_position > 0),
                       SessionResult.grid_position))).label("avg_grid"),
        func.avg(case((and_(is_race, CLASSIFIED, ~NOT_CLASSIFIED,
                            SessionResult.position_finished.isnot(None)),
                       SessionResult.position_finished))).label("avg_finish"),
    ]


def stats_from_row(row) -> dict:
    """A stat_columns() result row as a plain dict (Decimal -> float, None stays None)."""
    return {
        "races": row.races,
        "points": float(row.points),
        "wins": row.wins,
        "poles": row.poles,
        "dnfs": row.dnfs,
        "avg_qualifying": None if row.avg_qualifying is None else float(row.avg_qualifying),
        "avg_grid": None if row.avg_grid is None else float(row.avg_grid),
        "avg_finish": None if row.avg_finish is None else float(row.avg_finish),
    }


def team_path(team_names: list[str]) -> list[str]:
    """Teams in the order a driver raced for them, with repeats in a row collapsed.

    ["Red Bull", "Red Bull", "Racing Bulls"] -> ["Red Bull", "Racing Bulls"].
    A driver who goes back to an old team keeps it twice: A, B, A.
    """
    path: list[str] = []
    for name in team_names:
        if not path or path[-1] != name:
            path.append(name)
    return path


def driver_team_rows(db: Session, driver_id: int, season: int | None = None):
    """(season, team) for each Race/Sprint result of the driver, oldest first.

    Qualifying rows are left out because the team on them is not what the
    standings credit points to, which only the Race and Sprint rows are.
    """
    query = (
        db.query(Race.season, Constructor.name.label("team"))
        .select_from(SessionResult)
        .join(Constructor, SessionResult.team_id == Constructor.id)
        .join(Race, SessionResult.race_id == Race.id)
        .filter(SessionResult.driver_id == driver_id,
                SessionResult.session_type.in_(["Race", "Sprint"]))
    )
    if season is not None:
        query = query.filter(Race.season == season)
    return query.order_by(Race.season, Race.round_num, SessionResult.id).all()


@dataclass
class DriverSeasonStats:
    name: str
    team: str  # the last team they raced for that season
    teams: list[str]  # every team that season, in order (the last one is `team`)
    races: int  # Race entries, including any he did not start
    points: float  # Race + Sprint points, same as the championship standings
    wins: int  # Race wins only
    poles: int  # Qualifying P1
    dnfs: int  # started the race but did not finish; a "Did not start" is not a DNF
    avg_qualifying: float | None  # average Qualifying position (not the starting grid)
    avg_grid: float | None  # average Race grid slot over races he started, pit-lane starts (0) ignored
    avg_finish: float | None  # average finish, classified finishes only (not-classified results left out)


def get_driver_season_stats(db: Session, season: int, driver_ref: str) -> DriverSeasonStats | None:
    """None if the driver doesn't exist or has no Race results that season."""
    driver = db.query(Driver).filter(Driver.driver_ref == driver_ref).first()
    if driver is None:
        return None

    totals = (
        db.query(*stat_columns())
        .select_from(SessionResult)
        .join(Race, SessionResult.race_id == Race.id)
        .filter(SessionResult.driver_id == driver.id, Race.season == season)
        .one()
    )
    if totals.races == 0:
        return None

    teams = team_path([row.team for row in driver_team_rows(db, driver.id, season)])
    return DriverSeasonStats(name=driver.full_name, team=teams[-1], teams=teams,
                             **stats_from_row(totals))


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
        first_driver_avg_qualifying_position=first.avg_qualifying,
        first_driver_avg_grid_position=first.avg_grid,
        first_driver_avg_finish_position=first.avg_finish,
        second_driver_name=second.name,
        second_driver_team=second.team,
        second_driver_races=second.races,
        second_driver_points=second.points,
        second_driver_wins=second.wins,
        second_driver_poles=second.poles,
        second_driver_dnf=second.dnfs,
        second_driver_avg_qualifying_position=second.avg_qualifying,
        second_driver_avg_grid_position=second.avg_grid,
        second_driver_avg_finish_position=second.avg_finish,
    )
