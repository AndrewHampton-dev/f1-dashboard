"""Queries behind the Driver History page: a driver's single season, and their career.

The numbers come from head_to_head.stat_columns(), the same definitions the
head-to-head page uses.
"""
from sqlalchemy.orm import Session

from backend.head_to_head import (
    NoResultsError,
    driver_team_rows,
    get_driver_season_stats,
    stat_columns,
    stats_from_row,
    team_path,
)
from backend.models import Driver, Race, SessionResult
from backend.schemas import (
    DriverCareer,
    DriverOption,
    DriverSeasonSummary,
    SeasonStatsRow,
    StatLine,
)


def get_all_drivers(db: Session) -> list[DriverOption]:
    """Every driver with at least one Race result, by name (fills the Overall dropdown)."""
    drivers = (
        db.query(Driver)
        .filter(
            db.query(SessionResult.id)
            .filter(SessionResult.driver_id == Driver.id, SessionResult.session_type == "Race")
            .exists()
        )
        .order_by(Driver.full_name)
        .all()
    )
    return [DriverOption(driver_ref=d.driver_ref, code=d.code, full_name=d.full_name) for d in drivers]


def get_driver_season_summary(db: Session, season: int, driver_ref: str) -> DriverSeasonSummary:
    """One driver's season. Raises NoResultsError if they have no Race results in it."""
    stats = get_driver_season_stats(db, season, driver_ref)
    if stats is None:
        raise NoResultsError(f"No race results for '{driver_ref}' in season {season}")
    driver = db.query(Driver).filter(Driver.driver_ref == driver_ref).one()
    return DriverSeasonSummary(
        driver_ref=driver.driver_ref,
        name=driver.full_name,
        code=driver.code,
        season=season,
        teams=stats.teams,
        races=stats.races,
        points=stats.points,
        wins=stats.wins,
        poles=stats.poles,
        dnfs=stats.dnfs,
        avg_qualifying=stats.avg_qualifying,
        avg_grid=stats.avg_grid,
        avg_finish=stats.avg_finish,
    )


def get_driver_career(db: Session, driver_ref: str) -> DriverCareer:
    """A season-by-season table plus career totals.

    Only seasons with at least one Race result are listed. Raises NoResultsError
    if the driver doesn't exist or has none.
    """
    driver = db.query(Driver).filter(Driver.driver_ref == driver_ref).first()
    if driver is None:
        raise NoResultsError(f"No race results for '{driver_ref}'")

    rows = (
        db.query(Race.season, *stat_columns())
        .select_from(SessionResult)
        .join(Race, SessionResult.race_id == Race.id)
        .filter(SessionResult.driver_id == driver.id)
        .group_by(Race.season)
        .order_by(Race.season)
        .all()
    )
    # A season where the driver only has Qualifying (or Sprint) rows isn't one they raced.
    season_rows = [row for row in rows if row.races > 0]
    if not season_rows:
        raise NoResultsError(f"No race results for '{driver_ref}'")
    seasons_raced = [row.season for row in season_rows]

    # The career line is its own query rather than math on the season rows: an
    # average of season averages is wrong when the seasons have different numbers
    # of races (3 races averaging P1 and 20 averaging P10 is ~P8.8, not P5.5).
    totals = (
        db.query(*stat_columns())
        .select_from(SessionResult)
        .join(Race, SessionResult.race_id == Race.id)
        .filter(SessionResult.driver_id == driver.id, Race.season.in_(seasons_raced))
        .one()
    )

    team_rows = [row for row in driver_team_rows(db, driver.id) if row.season in seasons_raced]
    teams_by_season: dict[int, list[str]] = {season: [] for season in seasons_raced}
    for row in team_rows:
        teams_by_season[row.season].append(row.team)

    return DriverCareer(
        driver_ref=driver.driver_ref,
        name=driver.full_name,
        code=driver.code,
        nationality=driver.nationality or None,
        teams=team_path([row.team for row in team_rows]),
        totals=StatLine(**stats_from_row(totals)),
        seasons=[
            SeasonStatsRow(season=row.season, teams=team_path(teams_by_season[row.season]),
                           **stats_from_row(row))
            for row in season_rows
        ],
    )
