import datetime

import pandas as pd
import pytest
from sqlalchemy.exc import IntegrityError

from backend.Load_Schedule import load_schedule, schedule_to_rows
from backend.models import Race

SEASON = 2025


def make_schedule(*events):
    """Build a DataFrame with the same columns/dtypes FastF1 gives us."""
    return pd.DataFrame(
        {
            "RoundNumber": [e[0] for e in events],
            "EventName": [e[1] for e in events],
            "Location": [e[2] for e in events],
            "EventDate": pd.to_datetime([e[3] for e in events]),
        }
    )


BAHRAIN = (4, "Bahrain Grand Prix", "Sakhir", "2025-04-13")
JEDDAH = (5, "Saudi Arabian Grand Prix", "Jeddah", "2025-04-20")


def test_schedule_to_rows_converts_fields():
    rows = schedule_to_rows(make_schedule(BAHRAIN), SEASON)

    assert rows == [{
        "season": SEASON,
        "round_num": 4,
        "race_name": "Bahrain Grand Prix",
        "circuit_name": "Sakhir",
        "event_date": datetime.date(2025, 4, 13),
    }]


def test_schedule_to_rows_missing_date_becomes_none():
    schedule = make_schedule(BAHRAIN)
    schedule["EventDate"] = pd.NaT

    assert schedule_to_rows(schedule, SEASON)[0]["event_date"] is None


def test_load_schedule_inserts_races(db_session):
    count = load_schedule(db_session, SEASON, make_schedule(BAHRAIN, JEDDAH))

    assert count == 2
    races = db_session.query(Race).order_by(Race.round_num).all()
    assert [(r.round_num, r.race_name, r.event_date) for r in races] == [
        (4, "Bahrain Grand Prix", datetime.date(2025, 4, 13)),
        (5, "Saudi Arabian Grand Prix", datetime.date(2025, 4, 20)),
    ]


def test_load_schedule_twice_updates_in_place(db_session):
    load_schedule(db_session, SEASON, make_schedule(BAHRAIN))
    original_id = db_session.query(Race).one().id

    # Same race again, but the date moved. Plus one new race.
    moved = (4, "Bahrain Grand Prix", "Sakhir", "2025-04-14")
    load_schedule(db_session, SEASON, make_schedule(moved, JEDDAH))
    db_session.expire_all()  # drop cached objects so we re-read from the DB

    races = db_session.query(Race).order_by(Race.round_num).all()
    assert len(races) == 2                              # no duplicate Bahrain
    assert races[0].id == original_id                   # same row, not delete + insert
    assert races[0].event_date == datetime.date(2025, 4, 14)


def test_race_season_and_round_must_be_unique(db_session):
    db_session.add(Race(season=SEASON, round_num=4, race_name="A", circuit_name="x"))
    db_session.flush()
    db_session.add(Race(season=SEASON, round_num=4, race_name="B", circuit_name="y"))
    with pytest.raises(IntegrityError):
        db_session.flush()
