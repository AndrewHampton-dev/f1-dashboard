"""Logic that combines several repository calls into what an endpoint returns.

Repositories fetch one thing from the database. Services put those pieces
together (here: the home page's summaries and race info).
"""
from datetime import date, datetime, timezone

from sqlalchemy.orm import Session

from backend.models import Race
from backend.repositories import get_constructor_standings, get_driver_standings
from backend.schemas import HomeDashResponse, LeaderChallengerSummary, RaceInfoSummary


def get_race_info(db: Session, season: int, today: date | None = None) -> RaceInfoSummary:
    """How many races are left, and which one is next.

    A race counts as "remaining" while its event_date is today or later, so race
    day itself still counts. Races with no event_date are ignored; run
    load_schedule first. event_date is a UTC date, so `today` is too.
    """
    if today is None:
        today = datetime.now(timezone.utc).date()

    remaining = db.query(Race).filter(Race.season == season, Race.event_date >= today)
    next_race = remaining.order_by(Race.round_num).first()
    return RaceInfoSummary(
        race_remaining=remaining.count(),
        next_race=next_race.race_name if next_race else None,
        next_race_date=next_race.event_date if next_race else None,
    )


def _leader_challenger_summary(entries: list[tuple[str, float]]) -> LeaderChallengerSummary:
    """entries = [(name, points), ...] already sorted best first, at least 3 long.

    Every gap is measured from the leader, so the leader's own gap is their
    lead over second place.
    """
    (first, first_pts), (second, second_pts), (third, third_pts) = entries[:3]
    return LeaderChallengerSummary(
        leader_name=first,
        leader_points=first_pts,
        leader_points_gap=first_pts - second_pts,
        second_challenger_name=second,
        second_challenger_points=second_pts,
        second_challenger_points_gap=first_pts - second_pts,
        third_challenger_name=third,
        third_challenger_points=third_pts,
        third_challenger_points_gap=first_pts - third_pts,
    )


def get_home_summary(db: Session, season: int, today: date | None = None) -> HomeDashResponse | None:
    """Everything the home page shows. None if there aren't 3+ drivers and teams yet."""
    drivers = get_driver_standings(db, season)
    constructors = get_constructor_standings(db, season)
    if len(drivers) < 3 or len(constructors) < 3:
        return None

    return HomeDashResponse(
        constructor_summary=_leader_challenger_summary(
            [(row.team, row.points) for row in constructors]
        ),
        driver_summary=_leader_challenger_summary(
            [(row.name, row.points) for row in drivers]
        ),
        race_info=get_race_info(db, season, today),
        constructor_standings=constructors,
        driver_standings=drivers,
    )
