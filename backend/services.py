from datetime import date, datetime, timezone

from sqlalchemy.orm import Session

from backend.models import Race
from backend.repositories import get_constructor_standings, get_driver_standings
from backend.schemas import HomeDashResponse, LeaderChallengerSummary, RaceInfoSummary


def get_race_info(db: Session, season: int, today: date | None = None) -> RaceInfoSummary:
    if today is None:
        today = datetime.now(timezone.utc).date()

    remaining = db.query(Race).filter(Race.season == season, Race.event_date >= today)
    next_race = remaining.order_by(Race.round_num).first()
    return RaceInfoSummary(
        race_remaining=remaining.count(),
        next_race=next_race.race_name if next_race else None,
        next_race_date=next_race.event_date if next_race else None,
    )


def _leader_challenger_summary(entries: list[tuple[str, int]]) -> LeaderChallengerSummary:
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
    drivers = get_driver_standings(db, season)
    constructors = get_constructor_standings(db, season)
    if len(drivers) < 3 or len(constructors) < 3:
        return None

    return HomeDashResponse(
        constructor_summary=_leader_challenger_summary(
            [(row.team, int(row.points)) for row in constructors]
        ),
        driver_summary=_leader_challenger_summary(
            [(row.name, row.points) for row in drivers]
        ),
        race_info=get_race_info(db, season, today),
        constructor_standings=constructors,
        driver_standings=drivers,
    )
