"""Queries behind the Driver History "Individual Tracks" tab: how one driver has done at each circuit.

A circuit is identified by Race.circuit_name (FastF1's "Location", e.g. "Monza"), the same text in
every season, so a track is one group however the Grand Prix was named that year. FastF1 does not
always spell a location the same way twice, so CIRCUIT_ALIASES folds the known variants into one name.

Only weekends where the driver has a Race result count, in the stats and in the visit list alike.
A weekend with just a Qualifying or Sprint row is not one he raced, which is the rule the career
line already uses for seasons.

The stat line comes from head_to_head.stat_columns(), the one place the stat rules live, so the
numbers here can't disagree with the season and career lines. The per-weekend "outcome" is built
from the same CLASSIFIED / DID_NOT_START / NOT_CLASSIFIED expressions for the same reason: the
number of "dnf" weekends at a circuit is that circuit's DNFs.
"""
from sqlalchemy import and_, case, select
from sqlalchemy.orm import Session

from backend.head_to_head import (
    CLASSIFIED,
    DID_NOT_START,
    NOT_CLASSIFIED,
    NoResultsError,
    stat_columns,
    stats_from_row,
)
from backend.models import Constructor, Driver, Race, SessionResult
from backend.track_schemas import DriverTracks, TrackRow, TrackVisit

# Circuits that FastF1 has spelled two ways in different seasons: the spelling seen -> the name
# shown. When two rows of the Individual Tracks table are really one circuit, add the pair here.
# (A fix in dim_races would not last: load_schedule.py rewrites circuit_name from FastF1.)
#
# Do not merge on the Grand Prix name alone: the 2026 "Bahrain Grand Prix" was held at Sepang
# (FastF1 location "Kuala Lumpur"), which is not Sakhir.
CIRCUIT_ALIASES = {
    "Monte Carlo": "Monaco",
    "Yas Island": "Yas Marina",
}


def canonical_circuit(name: str) -> str:
    return CIRCUIT_ALIASES.get(name, name)


# The same thing inside a query. With no aliases a CASE has nothing to match, so use the column.
_CIRCUIT = (
    case(CIRCUIT_ALIASES, value=Race.circuit_name, else_=Race.circuit_name)
    if CIRCUIT_ALIASES else Race.circuit_name
)

# The same classification the DNF and Avg Finish stats use, as one word per Race row.
# The order matters: a "Did not start" is never a finish, and an NC is a finish by status
# that the official classification rejects.
_OUTCOME = case(
    (DID_NOT_START, "dns"),
    (and_(CLASSIFIED, NOT_CLASSIFIED), "nc"),
    (CLASSIFIED, "finished"),
    else_="dnf",
)


def get_driver_tracks(db: Session, driver_ref: str) -> DriverTracks:
    """Every circuit the driver has raced at, with his stats there and each weekend.

    Raises NoResultsError if the driver doesn't exist or has no Race result.
    """
    driver = db.query(Driver).filter(Driver.driver_ref == driver_ref).first()
    if driver is None:
        raise NoResultsError(f"No race results for '{driver_ref}'")

    # The weekends he raced: everything below is limited to these.
    raced = select(SessionResult.race_id).where(
        SessionResult.driver_id == driver.id, SessionResult.session_type == "Race")

    stat_rows = (
        db.query(_CIRCUIT.label("circuit"), *stat_columns())
        .select_from(SessionResult)
        .join(Race, SessionResult.race_id == Race.id)
        .filter(SessionResult.driver_id == driver.id, SessionResult.race_id.in_(raced))
        .group_by("circuit")  # by the label: the CASE would otherwise be written twice in the SQL
        .all()
    )
    if not stat_rows:
        raise NoResultsError(f"No race results for '{driver_ref}'")

    # Every session row of those weekends: up to three per weekend (Qualifying, Sprint, Race).
    rows = (
        db.query(
            Race.id.label("race_id"), Race.circuit_name, Race.season, Race.round_num, Race.race_name,
            Constructor.name.label("team"), SessionResult.session_type,
            SessionResult.grid_position, SessionResult.position_finished,
            SessionResult.points_scored, SessionResult.status, _OUTCOME.label("outcome"),
        )
        .select_from(SessionResult)
        .join(Race, SessionResult.race_id == Race.id)
        .join(Constructor, SessionResult.team_id == Constructor.id)
        .filter(SessionResult.driver_id == driver.id, SessionResult.race_id.in_(raced))
        .order_by(Race.season, Race.round_num)
        .all()
    )
    weekends: dict[int, dict[str, object]] = {}
    for row in rows:
        weekends.setdefault(row.race_id, {})[row.session_type] = row

    visits_at: dict[str, list[TrackVisit]] = {}
    for sessions in weekends.values():  # insertion order = season, round order
        race = sessions["Race"]  # every weekend here has one: that is what `raced` selects
        qualifying = sessions.get("Qualifying")
        visits_at.setdefault(canonical_circuit(race.circuit_name), []).append(TrackVisit(
            season=race.season,
            round_num=race.round_num,
            race_name=race.race_name,
            team=race.team,
            qualifying_position=None if qualifying is None else qualifying.position_finished,
            grid_position=race.grid_position,
            finish_position=race.position_finished,
            outcome=race.outcome,
            status=race.status,
            points=sum(float(s.points_scored or 0.0) for name, s in sessions.items()
                       if name in ("Race", "Sprint")),
        ))

    tracks = [
        TrackRow(circuit=row.circuit, visits=visits_at[row.circuit], **stats_from_row(row))
        for row in stat_rows
    ]
    tracks.sort(key=lambda track: (-track.races, track.circuit))
    return DriverTracks(
        driver_ref=driver.driver_ref, name=driver.full_name, code=driver.code, tracks=tracks)
